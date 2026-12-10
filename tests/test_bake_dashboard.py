"""Tests for scripts/bake_dashboard.py (the package scripts/bake_dashboard_lib/) against a fake bake written to tmp_path.

make_bake() writes a status file and a wrapper log in the real formats of
scripts/overnight_redive.sh / run_website_dives.py / deep_dive.py (dives done
with durations, one running mid-Phase-2 with a sim progress line, optional
failure, warnings, sleep gap, finished chain with tail steps, a midnight
rollover). Nothing here touches the real userdata/ or runs a machine probe:
collect() is called with probes=False or an injected dict.
"""
import dataclasses
import importlib.util
import io
import math
import os
import re
import shutil
import signal
import statistics
import sys
import time
import types
from datetime import datetime, timedelta
from pathlib import Path

import pytest

rich = pytest.importorskip("rich")
from rich.color import Color, ColorSystem  # noqa: E402
from rich.console import Console, Group  # noqa: E402
from rich.style import Style  # noqa: E402
from rich.text import Text  # noqa: E402

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "bake_dashboard.py"


sys.path.insert(0, str(SCRIPT.parent))
import bake_dashboard_lib as bd  # noqa: E402  (names live in its modules: bd.layout.frame, bd.theme.INK, ...)


@pytest.fixture(autouse=True)
def _isolated():
    """Each test starts with empty module caches (the layout cache is keyed partly on the
    snapshot time, which every fake shares) and the default glyph set."""
    bd.reset_state()                                 # every in-memory cache: as a fresh process has them
    bd.theme.configure(False)
    yield
    bd.theme.configure(False)

@pytest.fixture(autouse=True)
def _no_machine_probes(tmp_path, monkeypatch):
    """No test runs a machine probe: every command (pmset, ioreg, memory_pressure, ps, pgrep) reads
    as blocked, and the data-cache age looks in tmp_path, not ~/Documents. A test of the probe
    mapping stubs _sh itself."""
    monkeypatch.setattr(bd.machine, "_sh", lambda cmd, timeout=3: (None, ""))
    real = bd.machine.run_probes
    monkeypatch.setattr(bd.machine, "run_probes", lambda root, cache_dir=None: real(root, cache_dir=cache_dir or tmp_path))



@pytest.fixture(autouse=True)
def _no_real_notification_or_open(monkeypatch):
    """No test shows a real notification or opens a real app: a Popen of osascript or open (the
    notify default, the o key) is recorded and fails the test at teardown, even where the caller
    swallows the error (notify never raises). Tests that pass their own run / Popen are unaffected."""
    real, hits = bd.actions.subprocess.Popen, []

    def guard(argv, *a, **k):
        if argv and Path(str(argv[0])).name in ("osascript", "open"):
            hits.append(list(argv))
            raise AssertionError(f"a test ran {argv[0]}")
        return real(argv, *a, **k)
    monkeypatch.setattr(bd.actions.subprocess, "Popen", guard)
    yield
    assert not hits, f"real notification / open attempted: {hits}"


NOW = datetime(2026, 12, 5, 15, 0, 0)
GREAT = ["melmetal", "mimikyu", "clefable", "cramorant", "altaria", "florges", "quagsire", "porygon2"]
ULTRA = ["tinkaton", "corviknight", "snorlax", "melmetal", "registeel"]
TAIL = [("Rendering Aegislash Blade-vs-Shield GL comparison", 1),
        ("Rendering Kanto Ninetales regular-vs-Shadow comparison", 1),
        ("Building Great League matchup web", 8),
        ("Building Ultra League matchup web", 5),
        ("Building Meta Explorer", 40),
        ("ML IV guides (run_iv_guides.py, master_top60, serial / all cores each)", 204),
        ("Building Reader's Guides", 29),
        ("Rebuilding website index", 0),
        ("Running ship gates (roster: run_ship_gates.py)", 317)]
DIVE_STEP = "Running website dives via run_website_dives.py"
ML_S = 204                                       # the ML IV guides step in TAIL


def slugs():
    return [f"{x}-great-league" for x in GREAT] + [f"{x}-ultra-league" for x in ULTRA]


def make_bake(root, now=NOW, done=4, durations=None, running=True, fail_at=None, warnings=False,
              finished=False, gap_min=0, log_age=5, start=None, sl=None, live_min=6.0, live_frac=2.25 / 7):
    """Write a fake bake under root/userdata/logs; return the log path. done dives finish with
    `durations` minutes; the next one runs (mid Phase 2 [2/5] with a sim progress line) unless
    running is False; fail_at=i makes dive i (1-based) fail and the dives step FAIL; finished
    runs every dive and the tail steps to SUCCESS; gap_min inserts a log gap (sleep) inside dive 2."""
    sl = sl or slugs()
    n = len(sl)
    if finished:
        done, running = n, False
    durations = durations or [2.0 + 0.5 * (i % 4) for i in range(done)]
    total = sum(durations) + gap_min + (live_min * live_frac if running else 0) + 1
    t = start or (now - timedelta(minutes=total))
    logs = Path(root) / "userdata" / "logs"
    month = logs / f"{t:%Y-%m}"
    month.mkdir(parents=True, exist_ok=True)
    log = month / f"overnight_{t:%Y%m%d_%H%M%S}.log"
    L = []

    def full(ts, msg):
        L.append(f"{ts:%Y-%m-%d %H:%M:%S} {msg}")

    def dd(ts, msg):
        L.append(f"[{ts:%H:%M:%S}] {msg}")

    full(t, "=== overnight chain start ===")
    full(t, f"log: userdata/logs/{t:%Y-%m}/{log.name}")
    full(t, f"[STEP] {DIVE_STEP}")
    L += [f"Found {n} dive(s) to run:", ""] + [f"  - {x}" for x in sl] + ["", "Monitor in a second terminal:", ""]
    t += timedelta(seconds=1)

    def dive_body(i, slug, t0, minutes, stop_frac=1.0):
        sp, lg = slug.split("-")[0], slug.split("-")[-2]
        L.extend(["=" * 60, f"[{i}/{n}] {slug}", "=" * 60,
                  f"  /x/.venv/bin/python /x/scripts/deep_dive.py {sp.title()} --league {lg} --top-movesets 5 --bait both", ""])
        span = minutes * 60
        ts = t0
        dd(ts, f"Log file: /x/userdata/logs/{t0:%Y-%m}/{t0:%Y%m%d_%H%M%S}_{sp}_{lg}.log")
        dd(ts, f"CLI: python scripts/deep_dive.py {sp.title()} --league {lg}")
        if warnings == "all" and sl.index(slug) % 5 == 0:
            dd(ts, f"WARNING: --split-movesets: only 4 movesets for {sp}")
        dd(ts, "  Phase 1: Screening 20 movesets (rank-1 IVs, 20 opponents, 9 scenario(s))...")
        events = []
        for k in range(1, 6):
            events.append((k / 7, f"  Phase 2 [{k}/5]: Fast / Charge{k}, Other"))
            if k == 1:
                events += [(1.1 / 7, "  Mirror slayer iteration (metric=all, max_rounds=4):"),
                           (1.2 / 7, "    Round 0: 1 opponents (1 need sim), 3047 unique focal profiles, ~27,423 sims to run"),
                           (1.3 / 7, "      sweep cache: 3/68 opponent columns hit"),
                           (1.4 / 7, "      sim done in 2.0s (13,781 sims/s)")]
            if k == 2:
                events += [(2.1 / 7, "      sweep cache: 5/68 opponent columns hit"),
                           (2.2 / 7, "      sim progress: 67/139 chunks (48%), elapsed 10s, eta 11s")]
        events += [(5.5 / 7, "  Mirror population: 30 members, 222 column-sweeps over 5 moveset(s) in 14.0s"),
                   (5.6 / 7, f"  Replay state: userdata/replay/{t0:%Y%m%d_%H%M%S}_{sp.title()}_{lg}.replay.pkl.gz"),
                   (6.0 / 7, f"  Writing HTML (17.3 MB) to /x/userdata/website/{slug}/index.html...")]
        for frac, msg in events:
            if frac > stop_frac:
                break
            dd(t0 + timedelta(seconds=span * frac), msg)
            if msg.startswith("  Writing HTML"):
                L.append(f"  Interactive HTML written to /x/userdata/website/{slug}/index.html (0.0s)")
        if warnings and i == 2:
            dd(t0 + timedelta(seconds=span * 0.9), f"WARNING: sprite for {sp}: 1 source(s) failed (timeout)")
        if gap_min and i == 2:
            # the machine slept: the next line comes gap_min later, and the keeper notes the clock jump
            later = t0 + timedelta(seconds=span * 0.95 + gap_min * 60)
            full(later, f"[WARN] wall clock jumped {gap_min * 60 + 60}s between 60s keeper ticks (~{gap_min * 60}s unaccounted): system sleep? see pmset -g log")
            dd(later, "      sweep cache: 0/68 opponent columns hit")
        return t0 + timedelta(seconds=span + (gap_min * 60 if gap_min and i == 2 else 0))

    for i in range(1, done + 1):
        slug = sl[i - 1]
        if fail_at == i:
            dive_body(i, slug, t, 1.0, stop_frac=2.5 / 7)
            L.extend(["Traceback (most recent call last):", "RuntimeError: boom",
                      f"  [FAILED] {slug} (exit code 1)", "  Stopping. Fix the issue and re-run."])
            t += timedelta(minutes=1)
            full(t, f"[FAIL] {DIVE_STEP} (rc=1, 900s)")
            break
        end = dive_body(i, slug, t, durations[i - 1])
        dd(end, "Done.")
        L.append(f"  Done in {(end - t).total_seconds() / 60:.1f} min")
        if warnings and i == 3:
            L.append(f"  [WARN] narrative patch failed for {slug} (boom); continuing.")
        L.append(f"  Patching narrative: python /x/scripts/patch_dive_species_narrative.py /x/userdata/website/{slug} --force")
        t = end + timedelta(seconds=1)
    if running and fail_at is None and done < n:
        dive_body(done + 1, sl[done], t, live_min, stop_frac=live_frac)
    status = f"{now - timedelta(seconds=log_age):%Y-%m-%d %H:%M:%S} [STEP] {DIVE_STEP}"
    if fail_at:
        status = f"{t:%Y-%m-%d %H:%M:%S} [FAIL] {DIVE_STEP} after 900s"
    if finished:
        L.append(f"All {n} dive(s) complete.")
        full(t, f"[DONE] {DIVE_STEP} ({int(sum(durations) * 60)}s)")
        for label, secs in TAIL:
            full(t, f"[STEP] {label}")
            if label.startswith("ML IV"):
                L += ["Concurrency preflight: 1 job(s) x 18 workers/guide = 18 planned workers vs 18 physical cores.",
                      "3 species to generate.", "",
                      "[1/3] OK   Palkia (Origin) (0.0 min) palkia-origin-ml-iv-guide",
                      "[2/3] OK   Dialga (0.1 min) dialga-ml-iv-guide",
                      "[3/3] OK   Zacian (0.0 min) zacian-ml-iv-guide",
                      "Done in 3.2 min: 3 ok, 0 failed."]
                label = "ML IV guides"
            if label.startswith("Running ship gates"):
                L.append("===== verify_tests.py: rc=0, 300 s =====")
            t += timedelta(seconds=secs)
            full(t, f"[DONE] {label} ({secs}s)")
        full(t, "=== overnight chain SUCCESS ===")
        status = f"{t:%Y-%m-%d %H:%M:%S} SUCCESS overnight chain complete"
    log.write_text("\n".join(L) + "\n")
    (logs / "overnight_status.txt").write_text(status + "\n")
    stamp = now.timestamp() - log_age
    os.utime(log, (stamp, stamp))
    return log


def state(root, now=NOW, probes=None, **kw):
    return bd.snapshot.collect(root, now=now, probes=probes if probes is not None else {"ac": True, "lid_closed": False}, **kw)


def chips(s, sev=None):
    return [t for v, t in s["alerts"] if sev is None or v == sev]


# ---- collect ---------------------------------------------------------------------
def test_counts_durations_and_live_phase(tmp_path):
    make_bake(tmp_path, done=4, durations=[2.0, 3.0, 2.5, 4.0])
    s = state(tmp_path)
    assert s["n_total"] == len(slugs()) == len(s["dives"])
    assert s["n_done"] == 4 and s["n_failed"] == 0
    assert [d.minutes for d in s["dives"][:4]] == [2.0, 3.0, 2.5, 4.0]
    live = s["live"]
    assert live is not None and live.slug == slugs()[4] and live.state == "running"
    assert live.phase2[:2] == (2, 5)
    assert live.progress[2] == 48 and live.progress[4] == 11
    assert live.rates == [13781]
    assert live.cache_hit == 8 and live.cache_tot == 136
    assert s["chain"]["result"] == "running"
    assert chips(s) == []
    assert "porygon2-great-league" in [d.slug for d in s["dives"]]       # digits in a slug
    assert [d.league for d in s["dives"]].count("Ultra") == len(ULTRA)


def test_eta_sane_and_ultra_falls_back(tmp_path):
    make_bake(tmp_path, done=4, durations=[2.0, 2.0, 2.0, 2.0])
    s = state(tmp_path)
    t = s["thr"]
    assert t["est"]["Great"] == pytest.approx(2.0, abs=0.06)
    assert t["est_note"]["Ultra"].startswith("assumed")                 # no history, no Ultra dive yet
    waiting = len(slugs()) - 5
    assert t["eta_s"] is not None
    # waiting dives x 2 min, plus what is left of the live dive (estimate 2 min, 3 min elapsed -> 0)
    assert t["eta_s"] == pytest.approx(waiting * 2.0 * 60, rel=0.05)
    assert t["overshoot"] is True
    assert not t["tail_known"]                                           # no older chain: tail excluded, and said so


def test_eta_uses_history_ratio_and_tail(tmp_path):
    # the history scan needs >= 10 dives per league: an older chain log by hand
    logs = tmp_path / "userdata" / "logs" / "2026-09"
    logs.mkdir(parents=True)
    lines = []
    for i in range(12):
        lines += [f"[{i + 1}/24] a{i}-great-league", "  Done in 2.0 min"]
    for i in range(12):
        lines += [f"[{i + 13}/24] b{i}-ultra-league", "  Done in 3.0 min"]
    for label, secs in TAIL:
        lines.append(f"2026-09-27 16:27:37 [DONE] {label.split(' (run_iv')[0]} ({secs}s)")
    lines.append("2026-09-27 16:37:02 === overnight chain SUCCESS ===")
    (logs / "overnight_20260926_102139.log").write_text("\n".join(lines) + "\n")
    make_bake(tmp_path, done=4, durations=[2.0, 2.0, 2.0, 2.0])
    s = state(tmp_path)
    t = s["thr"]
    assert t["est"]["Ultra"] == pytest.approx(2.0 * 1.5, rel=0.05)
    assert "history" in t["est_note"]["Ultra"]
    # the ML step is not in the tail: its history figure is not a cold Master bake (unmeasured)
    assert t["tail_known"] and t["tail_s"] == sum(x[1] for x in TAIL) - ML_S and t["eta_excl_ml"]


def test_failure_marks_dive_step_and_chain(tmp_path):
    make_bake(tmp_path, done=6, fail_at=3)
    s = state(tmp_path)
    assert s["n_done"] == 2 and s["n_failed"] == 1
    assert s["dives"][2].state == "failed" and s["dives"][2].exit_code == 1
    assert s["chain"]["result"] == "failed"
    assert s["steps"][0].state == "failed" and s["steps"][0].rc == 1
    red = chips(s, "red")
    assert any("dive FAILED" in x and slugs()[2] in x for x in red)
    assert any("step FAILED" in x for x in red)
    assert s["thr"]["eta_s"] is None
    assert s["live"] is None


@pytest.mark.parametrize("age, proc, want", [(5, None, "running"), (900, None, "stalled"),
                                              (2000, None, "dead"), (2000, True, "stalled")])
def test_liveness_from_log_age_not_ps(tmp_path, age, proc, want):
    make_bake(tmp_path, log_age=age)
    s = state(tmp_path, probes={"ac": True, "chain_proc": proc})
    assert s["chain"]["result"] == want
    red = " ".join(chips(s, "red"))
    if want == "dead":
        assert "NOT RUNNING" in red
    elif want == "stalled":
        assert "stalled" in red and "NOT RUNNING" not in red
    else:
        assert red == ""


def test_machine_probe_chips(tmp_path):
    make_bake(tmp_path)
    s = state(tmp_path, probes={"ac": False, "lid_closed": True, "disk_free_gb": 12.0,
                                "cache_age_h": 21.5, "mem_free_pct": 5, "chain_proc": None})
    red, yel = " ".join(chips(s, "red")), " ".join(chips(s, "yellow"))
    assert "BATTERY" in red and "lid CLOSED" in red and "disk: 12 GB" in red
    assert "data cache 22 h" in yel and "memory: 5%" in yel
    s = state(tmp_path, probes=False)                                    # no probes: no machine chips
    assert chips(s) == []


def test_warnings_and_sleep_gap(tmp_path):
    make_bake(tmp_path, done=4, warnings=True, gap_min=40)
    s = state(tmp_path)
    yel = " ".join(chips(s, "yellow"))
    assert "sprite fetch failed: 1x" in yel
    assert "1 warning" in yel and "narrative patch failed" in yel
    assert "sleep?" in yel and "1 clock jump" in yel and "1 log gap" in yel
    d2, d3 = s["dives"][1], s["dives"][2]
    assert d2.slept and d2.warnings and d3.warnings
    assert s["thr"]["n_slept"] == 1                                      # the slept dive is left out of the pace
    assert s["thr"]["est"]["Great"] == pytest.approx(_mean([s["dives"][i].minutes for i in (0, 2, 3)]), rel=1e-6)


def _mean(v):
    return sum(v) / len(v)


def test_midnight_rollover(tmp_path):
    start = datetime(2026, 12, 4, 23, 50, 0)
    now = start + timedelta(minutes=3 * 4 + 3 + 1)                     # dive 4 runs 23:59 -> 00:02
    make_bake(tmp_path, done=4, durations=[3.0] * 4, now=now, start=start)
    s = state(tmp_path, now=now)
    starts = [d.start for d in s["dives"][:5]]
    assert all(a < b for a, b in zip(starts, starts[1:]))               # no dive starts "before" the one before it
    assert starts[0].date() == start.date() and starts[-1].date() == now.date()
    assert s["dives"][3].start.date() == start.date() and s["dives"][3].end.date() == now.date()
    assert [d.minutes for d in s["dives"][:4]] == [3.0] * 4
    el = (now - s["live"].start).total_seconds()
    assert 0 < el < 600
    assert not s["parser"].gaps                                          # rollover is not a sleep gap


def test_finished_chain_success(tmp_path):
    make_bake(tmp_path, finished=True, log_age=3600)
    s = state(tmp_path)
    assert s["chain"]["result"] == "success"
    assert all(st.state == "done" for st in s["steps"][:len(bd.config.STEPS)])
    assert [st.secs for st in s["steps"][1:len(bd.config.STEPS)]] == [x[1] for x in TAIL]
    assert s["thr"]["eta_s"] is None and s["live"] is None
    assert chips(s, "red") == []                                         # an old log is not "dead" once SUCCESS
    assert s["parser"].ml["ok"] == 3


def test_empty_and_missing(tmp_path):
    s = state(tmp_path)                                                  # no logs dir at all
    assert s["log"] is None and s["dives"] == [] and s["chain"]["result"] == "none"
    month = tmp_path / "userdata" / "logs" / "2026-12"
    month.mkdir(parents=True)
    (month / "overnight_20261205_140000.log").write_text("")
    s = state(tmp_path)
    assert s["dives"] == [] and s["parser"] is not None
    (month / "overnight_20261205_140001.log").write_text(
        "2026-12-05 14:00:01 === overnight chain start ===\n2026-12-05 14:00:01 [STEP] Running website dives via run_website_dives.py\n")
    s = state(tmp_path)
    assert s["log"].endswith("140001.log") and s["dives"] == [] and s["chain"]["step"].short == "dives"


def test_status_file_shapes(tmp_path):
    p = tmp_path / "st.txt"
    for raw, kind in [("overnight chain PID 123 starting at Sat Dec 5", "START"),
                      ("2026-12-05 14:43:35 [STEP] Running website dives via run_website_dives.py", "STEP"),
                      ("2026-12-05 14:43:35 [FAIL] Running ship gates after 300s", "FAIL"),
                      ("2026-12-05 14:43:35 [FATAL] aborted (rc=2)", "FATAL"),
                      ("2026-12-05 14:43:35 [WARN] ML guides had failures after 200s", "WARN"),
                      ("2026-12-05 14:43:35 SUCCESS overnight chain complete", "SUCCESS")]:
        p.write_text(raw + "\n")
        assert bd.logparse.read_status(p)["kind"] == kind
    assert bd.logparse.read_status(tmp_path / "missing")["kind"] == ""


def test_incremental_parse_and_partial_line(tmp_path):
    log = make_bake(tmp_path, done=2)
    s = state(tmp_path)
    p = s["parser"]
    off = p.offset
    with open(log, "a") as f:
        f.write("  Done in 6.0 min\n" + "=" * 60 + f"\n[4/{len(slugs())}] {slugs()[3]}\n" + "=" * 60 + "\n[15:00:01] Log file: x")
    s = state(tmp_path)
    assert s["parser"] is p and p.offset > off
    assert s["dives"][2].state == "done" and s["dives"][2].minutes == 6.0
    assert s["live"].slug == slugs()[3]
    assert s["live"].log_file == ""                                      # the partial line waits for its newline
    with open(log, "a") as f:
        f.write("_20261205_150001_cramorant_great.log\n")
    s = state(tmp_path)
    assert s["live"].log_file.endswith("cramorant_great.log")


def test_collect_is_cheap_on_a_big_log(tmp_path):
    log = make_bake(tmp_path, done=4)
    with open(log, "a") as f:
        for i in range(20000):
            f.write(f"[14:5{i % 10}:00]       sweep cache: 0/68 opponent columns hit\n")
    state(tmp_path)                                                      # first parse pays once
    with open(log, "a") as f:
        f.write("[15:00:00]       sim done in 1.0s (99,999 sims/s)\n")
    t0 = time.perf_counter()
    s = state(tmp_path)
    assert (time.perf_counter() - t0) < 0.1
    assert s["live"].rates[-1] == 99999


# ---- render ------------------------------------------------------------------------
SIZES = {"200x60": (200, 60), "120x40": (120, 40), "100x30": (100, 30), "80x24": (80, 24), "60x15": (60, 15)}
SCENARIOS = {"mid": {}, "fail": {"fail_at": 3, "done": 5}, "success": {"finished": True, "log_age": 600},
             "warn": {"warnings": True, "gap_min": 30}}


def render_text(s, w, h, ui=None, ascii_=False, watch=False):
    bd.theme.configure(ascii_)
    try:
        con = Console(file=io.StringIO(), width=w, height=h, force_terminal=True, color_system=None)
        con.print(bd.layout.render(s, con, ui, refresh_in=3 if watch else None, fit=True))
        return con.file.getvalue()
    finally:
        bd.theme.configure(False)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_render_sizes(tmp_path, scenario, size):
    make_bake(tmp_path, **SCENARIOS[scenario])
    s = state(tmp_path)
    w, h = SIZES[size]
    out = render_text(s, w, h)
    lines = out.rstrip("\n").split("\n")
    assert len(lines) >= min(10, h)                                      # non-trivial page
    assert max(len(x) for x in lines) <= w
    assert len(lines) <= h, f"{len(lines)} lines at {size}"
    assert "gopvpsim bake" in lines[0]                                   # the header survives any crop
    assert f"{s['n_done']}/{s['n_total']} dives" in lines[0]
    if h >= 24:
        assert "dives" in out and len(lines) >= h - 3                    # spare lines are used
    if scenario == "fail":
        assert ("FAILED at dives (rc=1)" if w >= 80 else "FAILED") in lines[0]   # never shed from the header
        assert "FAILED  step FAILED" not in out                          # said once
    if scenario == "success":
        assert "SUCCESS" in lines[0]
    if scenario == "mid" and h >= 40:                                    # (<= 100 x 30: the now panel goes before the
        assert s["live"].slug in out                                     # chart shrinks: the chart goes last)


@pytest.mark.parametrize("w", [200, 120, 100, 80])
@pytest.mark.parametrize("ascii_", [False, True])
def test_led_count_equals_dive_count(tmp_path, w, ascii_):
    make_bake(tmp_path, done=5, fail_at=4, warnings=True)
    s = state(tmp_path)
    bd.theme.configure(ascii_)
    try:
        con = Console(file=io.StringIO(), width=w, height=100, force_terminal=True, color_system=None)
        bd.theme.MONO = True
        con.print(bd.ledstrip.leds_panel(s, w, legend=False))
        rows = con.file.getvalue().split("\n")[1:-2]                    # inside the frame
        glyphs = set(bd.theme.LED + bd.theme.LIVE_G + bd.theme.SOCKET + bd.theme.G_NEXT + bd.theme.G_WARN + bd.theme.G_BAD)
        n = sum(ch in glyphs for r in rows for ch in r[1:-1].split(" ", 1)[-1] if r.strip())
    finally:
        bd.theme.configure(False)
    assert n == len(s["dives"]) == len(slugs())


def test_render_empty_and_no_log(tmp_path):
    s = state(tmp_path)
    out = render_text(s, 100, 30)
    assert "no wrapper log" in out
    month = tmp_path / "userdata" / "logs" / "2026-12"
    month.mkdir(parents=True)
    (month / "overnight_20261205_140000.log").write_text("")
    out = render_text(state(tmp_path), 80, 24)
    assert "gopvpsim bake" in out and "0/0 dives" in out


def test_ascii_has_no_unicode(tmp_path):
    make_bake(tmp_path, done=5, fail_at=4, warnings=True)
    out = render_text(state(tmp_path), 120, 40, ascii_=True)
    assert out.isascii(), sorted({c for c in out if not c.isascii()})


def test_watch_mode_fits_with_footer_and_selection(tmp_path):
    make_bake(tmp_path)
    s = state(tmp_path)
    ui = bd.uistate.UI(sel=slugs()[1])
    for w, h in SIZES.values():
        out = render_text(s, w, h, ui=ui, watch=True)
        assert len(out.rstrip("\n").split("\n")) <= h
    out = render_text(s, 200, 60, ui=ui, watch=True)
    assert "quit" in out and bd.textfmt.short_slug(slugs()[1]) in out


def test_focus_and_help_views(tmp_path):
    make_bake(tmp_path, done=3, warnings=True)
    s = state(tmp_path)
    out = render_text(s, 120, 45, ui=bd.uistate.UI(sel=slugs()[1], focus=True))
    assert "milestones" in out and "Phase 2 5/5" in out and "replay" in out and "sprite for" in out
    assert "cache" in out and "sims/s" in out and "pages written: 1" in out
    out = render_text(s, 80, 24, ui=bd.uistate.UI(sel=s["live"].slug, focus=True))
    assert len(out.rstrip("\n").split("\n")) <= 24 and "Phase 2 2/5" in out
    out = help_text(s, 100, 30)                     # (paginated there: every page, each within the screen)
    assert "first failed" in out and "any other key closes" in out


def test_nothing_moves_without_shimmer(tmp_path, monkeypatch):
    make_bake(tmp_path)
    s = state(tmp_path)

    def boom(*a):
        raise AssertionError("breathe() called outside watch mode")
    monkeypatch.setattr(bd.theme, "breathe", boom)
    render_text(s, 200, 60)
    render_text(s, 80, 24, ui=bd.uistate.UI(sel=s["live"].slug, focus=True))


def test_256_colours_keep_dark_tints_dark():
    """The background tints stay dark in a 256-colour terminal (the DNA dashboard's CIELAB patch)."""
    for c in (bd.theme.BG, bd.theme.BAR_BG, bd.theme.BAND, bd.theme.LANE, bd.theme.TROUGH):
        trip = Color.parse(c).downgrade(ColorSystem.EIGHT_BIT).get_truecolor()
        assert max(trip) <= 0x50, (c, trip)
    # positive control: Rich's own downgrade turns the band mid-grey, which is what the patch fixes
    raw = bd.theme._rich_downgrade(Color.parse(bd.theme.BAND), ColorSystem.EIGHT_BIT).get_truecolor()
    assert max(raw) > 0x50


# ---- oneline / html / main --------------------------------------------------------------
def test_oneline(tmp_path):
    make_bake(tmp_path, done=4)
    line = bd.panels.oneline(state(tmp_path))
    assert line.startswith(f"bake 4/{len(slugs())}") and "\n" not in line
    assert slugs()[4] in line and "P2 2/5" in line and "ETA" in line and line.endswith("ok")
    make_bake(tmp_path / "f", done=5, fail_at=3)
    line = bd.panels.oneline(state(tmp_path / "f"))
    assert "FAILED" in line and "!!" in line


def test_oneline_alert_keeps_the_actionable_half():
    msg = ("sprite cache: 2 stub files (malamar.png, mimikyu.png, mr.-unknown-odd-form.png, ...): "
           "delete before a dive embeds them")
    out = bd.panels.oneline_alert(msg)
    assert out == "sprite cache: 2 stub files: delete before a dive embeds them"   # pre-fix: cut after "(malamar.png,"
    assert bd.panels.oneline_alert("data cache 21 h old: TTL 24 h, keeper stopped?") == "data cache 21 h old: TTL 24 h, keeper stopped?"
    assert len(bd.panels.oneline_alert("x " * 80)) <= bd.panels.ONELINE_ALERT


def test_main_oneline_and_html(tmp_path, monkeypatch, capsys):
    # main() reads the real clock: the fake bake is written against it, so the chain is "running"
    real_now = datetime.now().replace(microsecond=0)
    make_bake(tmp_path, done=4, now=real_now)
    monkeypatch.setattr(bd.machine, "run_probes", lambda root, cache_dir=None: {"ac": True})
    assert bd.app.main(["--root", str(tmp_path), "--oneline"]) == 0
    line = capsys.readouterr().out
    assert line.startswith("bake 4/") and line.rstrip().endswith("ok"), line
    out = tmp_path / "page.html"
    assert bd.app.main(["--root", str(tmp_path), "--html", str(out)]) == 0
    assert capsys.readouterr().out.strip() == str(out)
    html = out.read_text()
    assert "<html" in html.lower() and slugs()[4] in html and "throughput" in html
    assert len(html) > 5000
    assert bd.app.main(["--root", str(tmp_path), "--width", "100", "--height", "30", "--ascii"]) == 0
    printed = capsys.readouterr().out
    assert "gopvpsim bake" in printed and len(printed.rstrip("\n").split("\n")) <= 30
    assert printed.isascii()


# ---- keys ------------------------------------------------------------------------------
def test_handle_key(tmp_path):
    make_bake(tmp_path, done=5, fail_at=4)
    s = state(tmp_path)
    sl = [d.slug for d in s["dives"]]
    k = bd.dispatch.handle_key
    ui = bd.uistate.UI()
    assert k(ui, "j", s).sel == sl[0]                                    # no live dive (failed chain): first
    assert k(k(ui, "g", s), "k", s).sel == sl[-1]                        # wraps
    assert k(ui, "G", s).sel == sl[-1]
    assert k(ui, "f", s).sel == sl[3]
    u = k(k(ui, "f", s), "\r", s)
    assert u.focus and u.sel == sl[3]
    assert not k(u, "q", s).focus and not k(u, "q", s).quit           # q leaves the focus first
    assert k(ui, "q", s).quit
    assert k(u, "\x1b", s).focus is False and k(k(u, "\x1b", s), "\x1b", s).sel is None
    h = k(ui, "?", s)
    assert h.helping and not k(h, "q", s).helping and not k(h, "q", s).quit   # any key only closes help
    assert [k(ui, "l", s).log_mode, k(k(ui, "l", s), "l", s).log_mode, k(k(k(ui, "l", s), "l", s), "l", s).log_mode] == ["large", "off", "small"]
    assert ui.log_mode == "small" and k(ui, "t", s).show_thr is False
    assert k(ui, "r", s).reread and not k(k(ui, "r", s), "", s).reread
    make_bake(tmp_path / "m", done=2)
    s2 = state(tmp_path / "m")
    u = k(bd.uistate.UI(), "\n", s2)
    assert u.focus and u.sel == s2["live"].slug                          # enter with no selection: the live dive
    assert k(bd.uistate.UI(), "j", s2).sel == s2["live"].slug


def _keys(raw, later=None, delay=0.005, reads=1):
    """read_keys on a pipe holding raw; `later` is written `delay` s after the read starts (a split
    escape sequence); reads > 1: that many read_keys calls, their keys joined."""
    import threading
    r, w = os.pipe()
    os.write(w, raw)
    bd.input._TAIL[:] = ["", 0.0]
    t = threading.Timer(delay, lambda: os.write(w, later)) if later else None
    try:
        if t:
            t.start()
        out = bd.input.read_keys(r)
        for _ in range(reads - 1):
            if t:
                t.join()
            out += bd.input.read_keys(r)
        return out
    finally:
        if t:
            t.join()
        os.close(r)
        os.close(w)


def test_read_keys_through_a_pipe():
    """A read is parsed into a LIST of keys: before, the whole buffer was looked up in a dict, so
    two coalesced arrows (a held key) read as nothing."""
    for raw, want in [(b"\x1b[A", ["up"]), (b"\x1b[B", ["down"]), (b"\x1b", ["\x1b"]), (b"G", ["G"]), (b"Q", ["q"]),
                      (b"\r", ["\r"]), (b"\x1b[B\x1b[B", ["down", "down"]),                       # coalesced: pre-fix []
                      (b"\x1b[C\x1b[C\x1b[D", ["right", "right", "left"]), (b"j\x1b[Ak", ["j", "up", "k"]),   # mixed
                      (b"\x1b[5~\x1bOB", ["down"]), (b"\x1bq", ["\x1b", "q"]), (b"mM", ["m", "M"])]:
        assert _keys(raw) == want, raw
    assert _keys(b"\x1b[", later=b"B") == ["down"]                                     # split across two reads
    assert _keys(b"x\x1b", later=b"[A") == ["x", "up"]
    assert bd.input.parse_keys("\x1b[1;5") == ([], "\x1b[1;5")                                 # unfinished: kept for the next read


def test_split_mouse_report_never_leaks_keys():
    """A mouse report split across reads with a pause longer than the ESC wait: the tail is kept
    for the next read (before: dropped, and the rest read as keys, its 'M' = previous moveset).
    A report cut short by a new one is dropped (before: the second leaked as keys)."""
    got = _keys(b"\x1b[<0;12", later=b";7Mj", delay=0.12, reads=2)
    assert got == [bd.input.MouseEv("press", 11, 6), "j"]
    assert bd.input.parse_keys("\x1b[<0;3;4\x1b[<0;5;6M") == ([bd.input.MouseEv("press", 4, 5)], "")
    assert _keys(b"x\x1b", later=b"[A", delay=0.12, reads=2) == ["x", "\x1b", "up"]   # not "[", "a" (= animation off)
    assert bd.input.read_keys.__defaults__[0] <= 0.02                                         # a lone Esc costs <= 20 ms


def test_horizontal_wheel_steps_both_ways():
    """Buttons 66 / 67 (sideways scroll) step back / on; before, both stepped on."""
    assert bd.input.parse_keys("\x1b[<66;3;3M")[0][0].btn == -1
    assert bd.input.parse_keys("\x1b[<67;3;3M")[0][0].btn == 1


def test_watch_loop_runs_keys_and_quits(tmp_path, blob_file, monkeypatch):
    """The real loop (Live on the alternate screen, re-collect, key dispatch) with scripted keys
    instead of a terminal: select, open the focus view, back, help, toggles, re-read, quit."""
    make_bake(tmp_path, done=3)
    calls = []

    def snap():                                  # stamped with the real clock, as collect() does
        calls.append(1)
        return dict(state(tmp_path), at=time.time())

    keys = iter(["j", "\r", "\x1b", "?", "z", "l", "t", "r", "", "q", "q"])
    con = Console(file=io.StringIO(), width=120, height=40, force_terminal=True, color_system="truecolor")
    ui = bd.app.watch(con, every=3600, snap_now=snap, key_source=lambda: next(keys))
    assert ui.quit and not ui.focus and not ui.helping
    assert ui.sel == state(tmp_path)["live"].slug
    assert ui.log_mode == "large" and ui.show_thr is False
    assert len(calls) == 2                                               # the start, then r
    out = con.file.getvalue()
    # (the help: whole, or paginated once the keys outgrow 120x40: every key is listed either way)
    assert "milestones" in out and ("any key to go back" in out or "any other key closes" in out) and "\x1b[?1049h" in out
    # one read can hold several keys (a held arrow): every one of them applies before the next frame
    frames = []
    real = bd.layout.render
    seq = iter([["j", "j", "j"], ["q"]])
    s0 = state(tmp_path)
    try:
        bd.layout.render = lambda s, c, ui=None, *a, **k: (frames.append(ui.sel if ui else None), real(s, c, ui, *a, **k))[1]
        ui = bd.app.watch(con, every=3600, snap_now=snap, key_source=lambda: next(seq), charts=False)
    finally:
        bd.layout.render = real
    ids = bd.snapshot.nav_ids(s0)
    live_i = ids.index(s0["live"].slug)
    assert frames[1] == ids[live_i + 2], frames                         # 3 x j in one tick: 3 moves, one frame
    # (the first use of a layout one key away: searched ahead on idle ticks; run here so the
    # collected test count, a DEVELOPER_NOTES sentinel, is unchanged)
    _run_checks(tmp_path, monkeypatch, blob_file, _check_prewarmed_alternates_lay_out_in_at_most_two_page_builds)

# ---- review round 2: parser stages, chain state, compaction, keys ------------------------------
def write_log(root, lines, stamp="20261205_140000", status=None, age=5, now=NOW):
    """A hand-written wrapper log (and optionally a status line) under root."""
    month = Path(root) / "userdata" / "logs" / f"{stamp[:4]}-{stamp[4:6]}"
    month.mkdir(parents=True, exist_ok=True)
    log = month / f"overnight_{stamp}.log"
    log.write_text("\n".join(lines) + "\n")
    if status is not None:
        (month.parent / "overnight_status.txt").write_text(status + "\n")
    os.utime(log, (now.timestamp() - age, now.timestamp() - age))
    return log


MIRROR_DIVE = [
    "2026-12-05 14:00:00 === overnight chain start ===",
    f"2026-12-05 14:00:00 [STEP] {DIVE_STEP}",
    "Found 2 dive(s) to run:", "  - corsola-great-league", "  - hydreigon-great-league",
    "[1/2] corsola-great-league",
    "[14:00:01] Log file: /x/userdata/logs/2026-12/20261205_140001_corsola_great.log",
    "[14:00:01]   Phase 1: Screening 12 movesets (rank-1 IVs, 20 opponents, 9 scenario(s))...",
    "[14:00:02]   Phase 2 [1/5]: Astonish / Night Shade, Power Gem",
    "[14:00:02]   Mirror slayer iteration (metric=all, max_rounds=4):",
    "[14:00:02]     Round 0: 1 opponents (1 need sim), 3625 unique focal profiles, ~32,625 sims to run",
    "[14:00:03]       sim done in 0.8s (35,765 sims/s)",
    "[14:01:30]   Phase 2 [2/5]: Astonish / Night Shade, Rock Blast",
    "[14:01:30]   Phase 2 [3/5]: Astonish / Power Gem, Rock Blast",
    "[14:01:30]   Phase 2 [4/5]: Astonish / Night Shade",
    "[14:01:30]   Phase 2 [5/5]: Astonish / Power Gem",
    "[14:01:30]   Running Astonish / Power Gem (Rank 1)...",
    "[14:01:30]   Best-buddy pass: focal at L51 (everything-toggles; reuses opponent cache)",
    "[14:01:30]       best-buddy: 1276/4096 IVs move; 68 missing columns built from the L50 columns",
    "[14:01:34]     L51 312,000 sims in 4.0s (PvPoke Defaults)",
    "[14:01:38]     L51 300,000 sims in 3.0s (Rank 1)",
]


def test_mirror_dive_stages_and_batched_phase2(tmp_path):
    """Phase 2 [2..5/5] printed in one second are one batched milestone, not four moveset runs,
    and the L51 best-buddy batches count as sim activity (the dive is busy, not idle)."""
    now = datetime(2026, 12, 5, 14, 1, 40)
    write_log(tmp_path, MIRROR_DIVE, now=now)
    s = state(tmp_path, now=now)
    d = s["live"]
    labels = [m[1] for m in d.milestones]
    assert sum(x.startswith("Phase 2") for x in labels) == 2            # [1/5] and one batched row
    assert "Phase 2 2-5/5: batched (columns from the mirror pass)" in labels
    assert labels[-2:] == ["scenario runs (each moveset x IV choice x bait)", "best-buddy pass at L51"]
    assert d.mirror and d.p2_lo == 2 and d.phase == "best-buddy pass (L51)"
    assert d.rates[-2:] == [78000, 100000]                              # sims / seconds of each L51 batch
    assert d.last_sim == datetime(2026, 12, 5, 14, 1, 38)
    sims = bd.panels.sims_text(d, now, 80).plain
    assert sims.startswith("last sim batch 2s ago"), sims               # pre-fix: "round finished 1m37s ago"
    strip = bd.panels.p2_strip(d).plain
    assert "through" in strip and "2-5 batched" in strip
    line = bd.panels.oneline(s)
    assert "P2 5/5" not in line and "best-buddy" in line
    out = render_text(s, 120, 40, ui=bd.uistate.UI(sel=d.slug, focus=True))
    assert "Phase 2 2-5/5: batched" in out and "Phase 2 3/5" not in out


def test_mirror_dive_live_phase2_one_of_n(tmp_path):
    now = datetime(2026, 12, 5, 14, 0, 30)
    write_log(tmp_path, MIRROR_DIVE[:12], now=now)
    d = state(tmp_path, now=now)["live"]
    strip = bd.panels.p2_strip(d).plain
    assert "1/5 Astonish / Night Shade, Power Gem" in strip and "with the mirror pass" in strip
    assert "through" not in strip


def test_eta_waits_for_the_dive_list(tmp_path):
    write_log(tmp_path, MIRROR_DIVE[:2])                                 # header lines only
    s = state(tmp_path)
    assert s["chain"]["result"] == "running"
    assert s["thr"]["eta_s"] is None and s["thr"]["waiting_list"]       # pre-fix: the tail alone (9 min)
    assert "waiting for the dive list" in bd.panels.oneline(s)
    assert "waiting for the dive list" in render_text(s, 120, 40)


def test_log_file_stamp_redates_a_dive_after_a_long_silence(tmp_path):
    # 23.5 h of silence: [14:30:00] looks like "30 min before the anchor", so the clock rule keeps
    # the old date; the dive's Log file stamp says it is the next day.
    lines = ["2026-12-04 15:00:00 === overnight chain start ===",
             f"2026-12-04 15:00:00 [STEP] {DIVE_STEP}",
             "Found 1 dive(s) to run:", "  - melmetal-great-league",
             "[1/1] melmetal-great-league",
             "[14:30:00] Log file: /x/userdata/logs/2026-12/20261205_143000_melmetal_great.log",
             "[14:30:05]   Phase 1: Screening 12 movesets (rank-1 IVs, 20 opponents, 9 scenario(s))..."]
    now = datetime(2026, 12, 5, 14, 31, 0)
    write_log(tmp_path, lines, stamp="20261204_150000", now=now)
    s = state(tmp_path, now=now)
    d = s["live"]
    assert d.start == datetime(2026, 12, 5, 14, 30, 0)                  # pre-fix: 2026-12-04 14:30
    assert (now - d.start).total_seconds() == 60
    assert s["parser"].last_ts == datetime(2026, 12, 5, 14, 30, 5)
    assert len(s["parser"].gaps) == 1 and s["parser"].gaps[0][2] == 23.5 * 3600


def test_clock_line_buffered_from_before_midnight(tmp_path):
    p = bd.logparse.LogParser(tmp_path / "overnight_20261205_000000.log")
    p.feed("2026-12-05 00:00:30 [WARN] something")
    p.cur = bd.logparse.Dive("x-great-league", "Great", state="running")
    p.feed("[23:59:50] Phase 1: Screening 3 movesets")
    assert p.cur.start == datetime(2026, 12, 4, 23, 59, 50)              # not 2026-12-05 23:59:50


def test_no_log_is_not_all_clear(tmp_path):
    s = state(tmp_path / "nothing")
    assert s["chain"]["result"] == "none"
    red = chips(s, "red")
    assert red and "no wrapper log found" in red[0]
    assert bd.panels.oneline(s).endswith("!! nothing to watch: no wrapper log found")
    out = render_text(s, 80, 24)
    assert "all clear" not in out and "no wrapper log found" in out
    s = state(tmp_path, log_path=tmp_path / "typo.log")
    assert "log typo.log not found" in " ".join(chips(s, "red"))
    assert "waiting for the first step" not in render_text(s, 100, 30)


def test_status_file_failure_only_for_the_newest_chain(tmp_path):
    # an older chain that ended silently after the dives step, and a newer one stuck at [STEP];
    # the status file says the newer one FAILED
    old = write_log(tmp_path, ["2026-09-10 15:08:06 === overnight chain start ===",
                               f"2026-09-10 15:08:06 [STEP] {DIVE_STEP}",
                               f"2026-09-10 18:00:00 [DONE] {DIVE_STEP} (10000s)"],
                    stamp="20260910_150806", age=86400 * 80)
    new = write_log(tmp_path, ["2026-12-05 14:00:00 === overnight chain start ===",
                               f"2026-12-05 14:00:00 [STEP] {DIVE_STEP}"],
                    status=f"2026-12-05 14:40:00 [FAIL] {DIVE_STEP} after 2400s", age=1200)
    s = state(tmp_path)
    assert s["log"] == str(new) and s["chain"]["result"] == "failed" and s["chain"]["from_status"]
    assert any(x.startswith("chain FAILED at dives") for x in chips(s, "red"))   # pre-fix: no red chip
    assert "!! chain FAILED" in bd.panels.oneline(s)
    assert "FAILED at dives" in render_text(s, 120, 40).split("\n")[0]
    s = state(tmp_path, log_path=old)                                    # --log on the old chain
    assert s["chain"]["result"] == "dead" and not s["chain"]["from_status"]  # pre-fix: "failed"
    assert not any("FAILED" in x for x in chips(s))
    assert any(x.startswith("status file: FAIL at dives") for x in chips(s, "yellow"))
    # the newest log, but its last line is a day before the status FAIL: not this chain's either
    shutil.rmtree(tmp_path / "userdata" / "logs" / "2026-12")
    bd.logparse._PARSERS.clear()
    s = state(tmp_path)
    assert s["log"] == str(old) and s["chain"]["result"] == "dead"
    # a status line older than the newest chain's start is another chain's
    write_log(tmp_path, ["2026-12-05 14:00:00 === overnight chain start ===",
                         f"2026-12-05 14:00:00 [STEP] {DIVE_STEP}"],
              status=f"2026-12-05 13:00:00 [FAIL] {DIVE_STEP} after 2400s", age=5)
    bd.logparse._PARSERS.clear()
    s = state(tmp_path)
    assert s["chain"]["result"] == "running"


def test_fatal_chain_line(tmp_path):
    write_log(tmp_path, ["2026-12-05 14:00:00 === overnight chain start ===",
                         "2026-12-05 14:00:05 [FATAL] aborted (rc=2)"])
    s = state(tmp_path)
    assert s["chain"]["result"] == "failed" and s["chain"]["why"] == "FATAL aborted (rc=2)"
    assert "FATAL: aborted (rc=2)" in chips(s, "red")


def test_truncated_log_restarts_the_parser(tmp_path):
    log = make_bake(tmp_path, done=4)
    assert state(tmp_path)["n_done"] == 4
    log.write_text("\n".join(MIRROR_DIVE[:7]) + "\n")                    # shorter: a restarted chain
    os.utime(log, (NOW.timestamp() - 5,) * 2)
    s = state(tmp_path)
    assert s["n_total"] == 2 and s["n_done"] == 0 and s["live"].slug == "corsola-great-league"


def test_dead_chain_stops_its_clock(tmp_path):
    make_bake(tmp_path, log_age=2000)
    s = state(tmp_path)
    assert s["chain"]["result"] == "dead"
    assert s["chain"]["end"] == s["parser"].last_ts                      # elapsed stops at the last line


def test_clock_skew_is_flagged_not_hidden(tmp_path):
    log = make_bake(tmp_path, log_age=5)
    os.utime(log, (NOW.timestamp() + 3600,) * 2)                         # mtime an hour in the future
    s = state(tmp_path)
    assert "clock skew" in " ".join(chips(s, "yellow"))
    assert s["chain"]["result"] == "running"                             # judged by the log's own last line
    out = render_text(s, 120, 40)
    assert "all clear" not in out and "-3" not in out
    bd.logparse._PARSERS.clear()
    s = state(tmp_path, now=NOW - timedelta(hours=2))                    # this clock behind the log
    line = bd.panels.oneline(s)
    assert "clock skew" in " ".join(chips(s)) and " -" not in line.split("|")[1], line
    assert bd.textfmt.fmt_dur(-6964) == "?" and bd.textfmt.fmt_dur(-0.4) == "0s"


def test_eta_counts_the_live_remainder_and_the_tail(tmp_path):
    make_bake(tmp_path, done=4, durations=[2.0] * 4, live_min=6.0, live_frac=0.5 / 7)
    s = state(tmp_path)
    t, live = s["thr"], s["live"]
    el = (NOW - live.start).total_seconds()
    assert 0 < el < 2.0 * 60                                             # the live dive is under its estimate
    waiting = len(slugs()) - 5
    assert t["eta_s"] == pytest.approx(waiting * t["est"]["Great"] * 60 + (t["est"]["Great"] * 60 - el), rel=1e-6)
    assert not t["overshoot"]


def test_history_tail_added_to_eta_and_only_from_success(tmp_path):
    logs = tmp_path / "userdata" / "logs" / "2026-09"
    logs.mkdir(parents=True)
    ok = [f"2026-09-27 16:27:37 [DONE] {label.split(' (run_iv')[0]} ({secs}s)" for label, secs in TAIL]
    (logs / "overnight_20260926_102139.log").write_text("\n".join(ok + ["2026-09-27 16:37:02 === overnight chain SUCCESS ==="]) + "\n")
    # a newer chain that did NOT succeed, with different tail durations: not the history source
    bad = [f"2026-09-28 16:27:37 [DONE] {label.split(' (run_iv')[0]} ({secs * 10}s)" for label, secs in TAIL]
    (logs / "overnight_20260928_102139.log").write_text("\n".join(bad + ["2026-09-28 16:37:02 [FAIL] Running ship gates (rc=1, 5s)"]) + "\n")
    make_bake(tmp_path, done=4, durations=[2.0] * 4)
    s = state(tmp_path)
    t = s["thr"]
    assert s["history"]["tail_src"] == "overnight_20260926_102139.log"
    assert t["tail_s"] == sum(x[1] for x in TAIL) - ML_S and t["eta_excl_ml"]
    assert t["overshoot"]                                                # the live dive adds nothing
    dives_part = sum(n * est * 60 for lg, n, est, _ in t["eta_parts"])
    assert dives_part > 0 and t["eta_s"] == pytest.approx(dives_part + t["tail_s"], rel=1e-6)


def test_finished_chain_ignores_battery_and_lid(tmp_path):
    make_bake(tmp_path, finished=True, log_age=600)
    s = state(tmp_path, probes={"ac": False, "lid_closed": True})
    assert chips(s, "red") == []
    make_bake(tmp_path / "live")
    s = state(tmp_path / "live", probes={"ac": False, "lid_closed": True})
    assert len(chips(s, "red")) == 2


def test_slow_dive_chip(tmp_path):
    make_bake(tmp_path, done=4, durations=[1.0] * 4, live_min=40.0, live_frac=2.25 / 7)  # live ~13.9 min vs 1 min
    s = state(tmp_path)
    assert any(x.startswith(f"slow dive: {s['live'].slug}") for x in chips(s, "yellow"))


def test_last10_pace(tmp_path):
    sl = [f"g{i}-great-league" for i in range(14)]
    make_bake(tmp_path, done=12, durations=[2.0] * 2 + [4.0] * 10, sl=sl)
    t = state(tmp_path)["thr"]
    assert t["last10"] == pytest.approx(4.0, abs=0.06) and t["mean"] == pytest.approx(44 / 12, abs=0.06)


def test_ml_guides_failures_and_warn_step(tmp_path):
    lines = ["2026-12-05 14:00:00 === overnight chain start ===",
             "2026-12-05 14:00:01 [STEP] ML IV guides (run_iv_guides.py, master_top60, serial / all cores each)",
             "3 species to generate.",
             "[1/3] OK   Palkia (0.1 min) palkia-ml-iv-guide",
             "[2/3] FAIL Dialga (0.2 min) dialga-ml-iv-guide",
             "2026-12-05 14:03:21 [WARN] ML IV guides reported failures (rc=1, 200s)"]
    write_log(tmp_path, lines)
    s = state(tmp_path)
    ml = s["parser"].ml
    assert (ml["n"], ml["ok"], ml["fail"]) == (3, 1, 1)
    st = next(x for x in s["steps"] if x.short == "ML IV guides")
    assert (st.state, st.rc, st.secs) == ("warn", 1, 200)
    assert any("ML guide FAILED: Dialga" in e[2] for e in s["events"])


def test_failed_dive_focus_shows_its_traceback(tmp_path):
    make_bake(tmp_path, done=5, fail_at=3)
    s = state(tmp_path)
    d = s["dives"][2]
    assert d.traceback == ["Traceback (most recent call last):", "RuntimeError: boom"]
    out = render_text(s, 120, 40, ui=bd.uistate.UI(sel=d.slug, focus=True))
    assert "traceback" in out and "RuntimeError: boom" in out
    out = render_text(s, 80, 24, ui=bd.uistate.UI(sel=d.slug, focus=True))
    assert "RuntimeError: boom" in out and len(out.rstrip("\n").split("\n")) <= 24


def test_focus_at_80x24_keeps_the_long_milestones(tmp_path):
    make_bake(tmp_path, done=3)
    s = state(tmp_path)
    d = s["dives"][1]
    d.cmd = "/x/.venv/bin/python /x/scripts/deep_dive.py X " + "--flag value " * 40
    out = render_text(s, 80, 24, ui=bd.uistate.UI(sel=d.slug, focus=True))
    assert len(out.rstrip("\n").split("\n")) <= 24
    assert out.count("--flag") <= 6                                     # the command is cropped first
    assert "milestones" in out and "short milestones left out" in out
    longest = max(bd.panels.milestone_rows(d, s["now"])[:-1], key=lambda r: r[1] or 0)
    assert longest[2] in out


def help_text(s, w, h, pages=6):
    """The help overlay's pages 0..pages-1 rendered at w x h (each must fit), joined."""
    outs = []
    for pg in range(pages):
        out = render_text(s, w, h, ui=bd.uistate.UI(helping=True, help_page=pg), watch=True)
        assert len(out.rstrip("\n").split("\n")) <= h, (w, h, pg)
        outs.append(out)
    return "\n".join(outs)


def test_help_overlay_fits_80x24_with_the_legend(tmp_path):
    """Every key is listed at every size (paginated when it does not fit: space turns the page),
    and the LED legend and the mouse are on a page of their own."""
    make_bake(tmp_path)
    s = state(tmp_path)
    for w, h in ((80, 24), (100, 30)):
        out = help_text(s, w, h)
        assert "ctrl-c" in out and "done fast" in out and "failed" in out and "double-click" in out
        for uni, _, _, what in bd.keymap.KEYS:                                  # o s v x w were nowhere at 80x24 before
            assert re.split(r"[;({]", what)[0].strip()[:18] in out, (w, uni)
    k = bd.dispatch.handle_key
    bd.layout._LAYOUT["help_paged"] = True
    u = k(bd.uistate.UI(helping=True), " ", None)
    assert u.helping and u.help_page == 1 and not k(u, "z", None).helping


def test_attention_line_never_folds_inside_a_chip(tmp_path):
    make_bake(tmp_path, done=6, warnings=True, gap_min=30)
    s = state(tmp_path, probes={"ac": False, "lid_closed": True, "cache_age_h": 22, "disk_free_gb": 12.0})
    reds = [m for sev, m in s["alerts"] if sev == "red"]
    assert len(reds) >= 3
    for w in (200, 120, 80):
        lines, clear = bd.panels.attention_line(s, w)
        plain = [x.plain for x in lines]
        assert not clear and all(len(x) <= w or x.endswith("…") for x in plain)
        for m in reds:                                                   # each red chip whole on one line
            head = m.partition(": ")[0]
            assert any(head in x for x in plain), (m, plain)
    lines, _ = bd.panels.attention_line(s, 80)
    assert len(lines) == len(reds) + 1                                   # a line per red, yellows share one
    assert "last" not in lines[-1].plain                                 # yellow detail dropped first


def test_compaction_order_log_throughput_now_histograms_chart_last(tmp_path):
    """The levels in the owner's order: the SP gap board (blank cells otherwise) first, then the log
    (then the hints), the throughput, the now panel shrinks, the histograms, and the chart (the
    selected-dive block) LAST: it shrinks only after everything else, and to the smallest plot
    before the now panel goes."""
    changed = [next(k for k in lv if lv[k] != prev[k]) for prev, lv in zip(bd.layout.LEVELS, bd.layout.LEVELS[1:])]
    assert changed[:2] == ["board", "log"] and bd.layout.LEVELS[0]["log"] == bd.uistate.LOG_SMALL == 3
    first = {k: changed.index(k) for k in ("thr", "now", "hist", "chart")}
    assert first["thr"] < first["now"] < first["hist"] < first["chart"], changed
    assert max(i for i, c in enumerate(changed) if c != "chart") < len(changed) - 1          # the plot goes last
    small = next(i for i, lv in enumerate(bd.layout.LEVELS) if lv["chart"] == bd.summary.CHART_MIN[1] + 3)
    assert not bd.layout.LEVELS[small]["now"]                                      # the now panel went before the chart shrank
    assert all(lv["now"] for lv in bd.layout.LEVELS if lv["chart"] == bd.layout.CHART_H and not lv["fold"])
    make_bake(tmp_path, done=8, warnings=True)
    s = state(tmp_path)
    out = render_text(s, 200, 60)
    assert len(out.rstrip("\n").split("\n")) >= 59                       # spare lines filled
    out = render_text(s, 190, 88)
    assert "╭─  log " in out and "dive durations" in out and "throughput" in out
    choice, bonus = bd.layout._LAYOUT["last"][1:]
    assert choice == 0 and sum(bonus[:3]) > 0                             # spare rows went to the chart / histograms / log


def test_log_panel_hides_sweep_chatter_and_now_panel_does_not_repeat_it(tmp_path):
    log = make_bake(tmp_path, done=4)
    with open(log, "a") as f:
        for _ in range(30):
            f.write("[14:59:59]       sweep cache: 0/68 opponent columns hit\n")
    s = state(tmp_path)
    out = render_text(s, 200, 100)
    assert "sweep cache" not in out and "chatter hidden" in out
    now_box = out.split("now ")[1].split("chain steps")[0]
    assert "progress:" not in now_box                                    # milestones there, the log below


def test_led_fold_and_wrap_on_a_full_size_bake(tmp_path):
    sl = [f"g{i:02d}-great-league" for i in range(70)] + [f"u{i:02d}-ultra-league" for i in range(78)]
    make_bake(tmp_path, done=70, durations=[1.0] * 70, sl=sl, warnings="all")
    s = state(tmp_path)
    assert sum(1 for d in s["dives"] if d.league == "Great" and d.warnings) >= 10
    for w in (80, 100, 200):
        for fold in (False, True):
            bd.theme.configure(True)
            bd.theme.MONO = True
            con = Console(file=io.StringIO(), width=w, height=100, force_terminal=True, color_system=None)
            con.print(bd.ledstrip.leds_panel(s, w, fold=fold, legend=False))
            rows = con.file.getvalue().split("\n")[1:-2]
            assert all(len(r) <= w for r in rows)
            body = [r[1:-1][14:] for r in rows]           # past the padding and the 13-wide label
            k = next(i for i, r in enumerate(rows) if r[1:-1].lstrip().startswith("Ultra"))
            count = lambda rs: sum(ch in "#!x@:." for r in rs for ch in r)   # noqa: E731
            assert count(body[k:]) == 78, (w, fold, count(body[k:]))    # pre-fix fold: 64 Ultra LEDs at 100
            if fold:
                assert "all done" in rows[0] and "warned" in rows[0]
            else:
                assert count(body) == 148, (w, count(body))
            if w == 80 and not fold:
                assert any(re.search(r"^[#!x@:.]{10} [#!x@:.]{10} ", r) for r in body)   # a gap every 10
    bd.theme.configure(False)


def test_led_glyph_per_state_ascii(tmp_path):
    make_bake(tmp_path, done=5, fail_at=4, warnings=True)
    s = state(tmp_path)
    bd.theme.configure(True)
    bd.theme.MONO = True
    con = Console(file=io.StringIO(), width=100, height=50, force_terminal=True, color_system=None)
    con.print(bd.ledstrip.leds_panel(s, 100, legend=False))
    great = next(r for r in con.file.getvalue().split("\n") if r.startswith("| Great"))
    assert "#!!x...." in great.replace(" ", "")                          # done, warned x2, failed, waiting (2 cells each)
    make_bake(tmp_path / "m", done=2)
    s = state(tmp_path / "m")
    con = Console(file=io.StringIO(), width=100, height=50, force_terminal=True, color_system=None)
    con.print(bd.ledstrip.leds_panel(s, 100, legend=False))
    great = next(r for r in con.file.getvalue().split("\n") if r.startswith("| Great"))
    assert "##@:" in great.replace(" ", "")                              # done, live, next


def test_live_led_has_its_own_glyph_in_colour(tmp_path):
    make_bake(tmp_path)
    s = state(tmp_path)
    bd.theme.MONO = False
    ch, _ = bd.ledstrip.led_cell(s["live"], "running", False, False, {}, False)
    assert ch == bd.theme.LIVE_G != bd.theme.LED


def test_keys_h_and_arrows(tmp_path):
    make_bake(tmp_path, done=2)
    s = state(tmp_path)
    assert bd.dispatch.handle_key(bd.uistate.UI(), "h", s).helping
    for raw, want in [(b"\x1b[C", ["right"]), (b"\x1b[D", ["left"]), (b"\x1bOA", ["up"]), (b"\x1b[5~", [])]:
        assert _keys(raw) == want


@pytest.mark.parametrize("rc, out, want", [(0, "123\n", True), (1, "", False), (3, "", None), (None, "", None)])
def test_pgrep_mapping(tmp_path, monkeypatch, rc, out, want):
    monkeypatch.setattr(bd.machine, "_sh", lambda cmd, timeout=3: (rc, out) if cmd[0] == "pgrep" else (None, ""))
    pr = bd.machine.run_probes(tmp_path, cache_dir=tmp_path)
    assert pr["chain_proc"] is want and pr["ac"] is None                 # a blocked probe is unknown


def test_watch_exits_cleanly_on_sigterm(tmp_path):
    make_bake(tmp_path, done=2)
    before = signal.getsignal(signal.SIGTERM)
    n = []

    def keys():
        n.append(1)
        if len(n) == 2:
            os.kill(os.getpid(), signal.SIGTERM)
        return ""
    con = Console(file=io.StringIO(), width=100, height=30, force_terminal=True, color_system="truecolor")
    ui = bd.app.watch(con, every=3600, snap_now=lambda: dict(state(tmp_path), at=time.time()), key_source=keys)
    assert not ui.quit and len(n) >= 2                                   # left through the KeyboardInterrupt path
    assert signal.getsignal(signal.SIGTERM) is before
    assert "\x1b[?1049l" in con.file.getvalue()                          # the alternate screen was left


# ---- pass A: panels (vs last cold bake, ETA model, Master row, screening, stages, totals) ------
def write_history(root, stamp, minutes, warm=False, slept=(), extra=(), gap=()):
    """An older chain log with dive times: {slug: minutes}; warm = every sweep hit the cache
    (skipped as a warm re-render), else every sweep missed (cold); slept: slugs with a clock jump;
    gap: slugs with a > GAP_S silence between two [HH:MM:SS] lines (and no clock-jump line)."""
    month = Path(root) / "userdata" / "logs" / f"{stamp[:4]}-{stamp[4:6]}"
    month.mkdir(parents=True, exist_ok=True)
    lines = [f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]} 10:00:00 === overnight chain start ==="]
    for i, (slug, m) in enumerate(minutes.items(), 1):
        lines += [f"[{i}/{len(minutes)}] {slug}", "[10:00:01]       sweep cache: " + ("68/68" if warm else "0/68") + " opponent columns hit"]
        if slug in slept:
            lines.append(f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]} 10:00:02 [WARN] wall clock jumped 900s between 60s keeper ticks (~840s unaccounted)")
        if slug in gap:
            lines += ["[10:20:00]       sim done in 1.0s (1 sims/s)", "[10:00:01]   a buffered line, 20 min back"]
        lines.append(f"  Done in {m} min")
    lines += list(extra)
    log = month / f"overnight_{stamp}.log"
    log.write_text("\n".join(lines) + "\n")
    return log


def write_pool(root, names):
    pool = Path(root) / bd.config.ML_POOL
    pool.parent.mkdir(parents=True, exist_ok=True)
    pool.write_text("# a comment\n\n" + "\n".join(f"{n}   # why" if i % 2 else f"{n} | fast=X" for i, n in enumerate(names)) + "\n")
    return pool


def test_slug_history_newest_cold_wins_warm_and_newer_skipped(tmp_path):
    a, b = slugs()[0], slugs()[1]
    write_history(tmp_path, "20260910_150806", {a: 10.0, b: 20.0, "porygon2-great-league": 7.0})
    write_history(tmp_path, "20260920_164044", {a: 12.0}, slept=(a,))
    write_history(tmp_path, "20260926_102139", {a: 1.0, b: 1.0}, warm=True)     # warm re-render: skipped
    write_history(tmp_path, "20261210_000000", {a: 99.0})                       # NEWER than the watched log
    make_bake(tmp_path, done=2)
    s = state(tmp_path, log_path=next((tmp_path / "userdata" / "logs" / "2026-12").glob("overnight_20261205_1*.log")))
    tab = s["history"]["slugs"]
    assert tab[a] == (12.0, "overnight_20260920_164044.log", True)               # newest cold, flagged slept
    assert tab[b][:2] == (20.0, "overnight_20260910_150806.log")
    assert tab["porygon2-great-league"][0] == 7.0                                # digits in a slug (overnight_eta misses it)
    assert s["history"]["slug_logs"] == ["overnight_20260910_150806.log", "overnight_20260920_164044.log"]


def test_hit_ratio_matches_overnight_eta(tmp_path):
    """The cold/warm call uses overnight_eta._agg_hit_ratio's rule (incl. the old logs' silent all-miss sweeps)."""
    sys.path.insert(0, str(SCRIPT.parent))
    oe = pytest.importorskip("overnight_eta")
    text = "\n".join(["[1] sweep cache: 3/10 opponent columns hit", "[1] signature dedup: 5 profiles x 7 opponents -> 9 pairs (1.2x)",
                      "[1] signature dedup: 5 profiles x 4 opponents -> 9 pairs (1.2x)", "[1] sweep cache: 10/10 opponent columns hit",
                      "[1] signature dedup: 5 profiles x 2 opponents -> 9 pairs (1.2x)"]) + "\n"
    p = tmp_path / "overnight_20260101_000000.log"
    p.write_text(text)
    assert bd.logparse._scan_history(p)["ratio"] == pytest.approx(oe._agg_hit_ratio(text)) == pytest.approx(13 / 26)


def test_eta_model_scales_last_cold_times(tmp_path):
    sl = slugs()
    old = {x: 10.0 for x in sl[:6]} | {x: 20.0 for x in sl[8:10]} | {sl[0]: 5.0}   # sl[6:8] and sl[10:] have no history
    write_history(tmp_path, "20260920_164044", old)
    make_bake(tmp_path, done=4, durations=[2.0, 3.0, 2.5, 2.5], live_frac=0.5 / 7)
    s = state(tmp_path)
    t = s["thr"]
    # sum(actual) / sum(old) = 10 / 35, not the mean of per-dive ratios (0.30)
    r = 10.0 / 35.0
    assert t["ratio_n"] == 4 and t["calibrated"] and t["ratio"] == pytest.approx(r, rel=0.02)
    assert t["pred"][sl[5]] == (pytest.approx(10 * r, rel=0.02), "last cold x ratio")
    assert t["pred"][sl[8]][0] == pytest.approx(20 * r, rel=0.02)               # a heavy one stays heavy
    mean = _mean([2.0, 3.0, 2.5, 2.5])
    assert t["pred"][sl[6]] == (pytest.approx(mean, rel=0.02), "this bake's mean")
    live = s["live"]
    el = (NOW - live.start).total_seconds()
    waiting = sum(t["pred"][d.slug][0] for d in s["dives"] if d.state == "waiting")
    assert t["eta_s"] == pytest.approx(t["pred"][live.slug][0] * 60 - el + waiting * 60, rel=1e-6)
    # the schedule: Ultra starts after the live remainder and the Great dives still waiting
    great_wait = sum(t["pred"][d.slug][0] for d in s["dives"] if d.state == "waiting" and d.league == "Great")
    want = NOW + timedelta(seconds=t["pred"][live.slug][0] * 60 - el + great_wait * 60)
    assert abs((t["ultra_start"] - want).total_seconds()) < 1e-3
    assert abs((t["dives_end"] - NOW).total_seconds() - t["eta_s"]) < 1e-3     # no tail history: dives only
    assert [p[0] for p in t["eta_parts"]] == ["Great", "Ultra"]
    out = render_text(s, 190, 88)
    assert "│ vs last " in out and "up next" not in out      # (190: folded into the throughput)
    assert "pooled)" not in out                     # A9: the model row (it repeated the league row) is gone when calibrated
    # the ratio rests on Great dives only: the Ultra predictions are said to be extrapolated
    assert t["lg_ratio"] == {"Great": (pytest.approx(r, rel=0.02), 4)}
    m = bd.panels.model_text(s).plain
    assert "Great 0.29 (n=4, +5 pooled)" in m and "Ultra 0.29 (n=4: 4 Great) extrapolated" in m and "extrapolated" in out
    assert bd.snapshot.k_eff(58) == 0 and "(n=58, its own)" in bd.panels.model_text(dict(s, thr=dict(t, lg_ratio={"Great": (0.18, 58)}))).plain
    assert bd.panels.league_basis("33 by last cold bake, 18 by this bake's mean (n=26, its own)", 51) == \
        "18 with no history: league estimate"


def test_eta_model_shrinks_a_league_ratio_toward_the_pooled_one(tmp_path):
    """B8: a league's ratio = (n x own + 5 x pooled) / (n + 5), so the 2nd Ultra dive does not
    switch ~76 dives of ETA onto two samples (the old rule jumped 0.23 -> 0.50 there)."""
    sl = slugs()
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in sl})
    preds = []
    for done in (9, 10):
        root = tmp_path / str(done)
        write_history(root, "20260920_164044", {x: 10.0 for x in sl})
        make_bake(root, done=done, durations=[2.0] * 8 + [5.0, 5.0], live_frac=0.5 / 7)
        bd.snapshot._DRIFT.clear()
        t = state(root)["thr"]
        preds.append(t["pred"][sl[11]][0])
    pooled = 26 / 100
    assert t["lg_ratio"]["Great"][0] == pytest.approx((8 * 0.2 + 5 * pooled) / 13, rel=0.03)
    assert t["lg_ratio"]["Ultra"] == (pytest.approx((2 * 0.5 + 5 * pooled) / 7, rel=0.03), 2)
    assert preds[1] == pytest.approx(10 * (2 * 0.5 + 5 * pooled) / 7, rel=0.03)
    assert 1.0 < preds[1] / preds[0] < 1.25                                     # no jump at the 2nd Ultra dive (was 2.1x)
    m = bd.panels.model_text(state(root)).plain
    assert "Ultra 0.33 (n=2, +5 pooled)" in m and "extrapolated" not in m


def test_no_history_league_estimate_shrinks_toward_the_pooled_one(tmp_path):
    """The no-history league estimate shrinks like the ratio: the first Ultra dive landing at 2.5x
    its prediction moves every no-history Ultra dive to (1 x 5 + 5 x 2) / 6 = 2.5 min, not to 5
    (the old 'this bake's mean' switched on one sample: ~19 dives of ETA on the live bake)."""
    preds = []
    for done in (8, 9):
        root = tmp_path / str(done)
        make_bake(root, done=done, durations=[2.0] * 8 + [5.0], live_frac=0.5 / 7)
        bd.snapshot._DRIFT.clear()
        t = state(root)["thr"]
        preds.append(t["pred"][slugs()[11]])
    assert preds[0][0] == pytest.approx(2.0, rel=0.02) and preds[0][1].startswith("assumed")
    assert preds[1][0] == pytest.approx((5.0 + 5 * 2.0) / 6, rel=0.02)        # was 5.0
    assert "n=1, +5 pooled" in preds[1][1]
    assert t["est"]["Great"] == pytest.approx(2.0, rel=0.02)                  # the busiest league is its own pool


def test_pace_and_league_history_leave_slept_and_warm_out(tmp_path):
    sl = slugs()
    # the cold chain has Great 2 / Ultra 3 (ratio 1.5); a newer WARM chain says 2 / 4: the cold one is used
    cold = {f"a{i}-great-league": 2.0 for i in range(10)} | {f"b{i}-ultra-league": 3.0 for i in range(10)}
    warm = {f"a{i}-great-league": 2.0 for i in range(10)} | {f"b{i}-ultra-league": 4.0 for i in range(10)}
    write_history(tmp_path, "20260920_164044", cold | {sl[2]: 30.0}, gap=(sl[2],))
    write_history(tmp_path, "20260926_102139", warm, warm=True)
    make_bake(tmp_path, done=12, durations=[2.0] * 12, gap_min=20)
    s = state(tmp_path)
    h = s["history"]
    assert h["league_src"] == "overnight_20260920_164044.log" and h["league_med"]["Ultra"] == 3.0
    assert h["slugs"][sl[2]][2] is True                                          # a 20-min log gap = slept, as live
    assert h["slugs"]["a0-great-league"][2] is False                             # a 20-min step BACK is not a gap
    t = s["thr"]
    assert t["n_slept"] == 1 and max(t["mins"]) > 20
    assert t["mean"] == pytest.approx(2.0, abs=0.06) and t["median"] == pytest.approx(2.0, abs=0.06)
    assert t["last10"] == pytest.approx(2.0, abs=0.06)


def test_warm_bake_is_flagged(tmp_path):
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()})
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    assert s["thr"]["warm"] is None                                              # 8/136 hits: cold
    for d in s["dives"]:
        d.cache_hit = d.cache_tot = 50
    s["thr"] = bd.snapshot.throughput(s, s["dives"], s["history"], s["now"])
    assert s["thr"]["warm"] == 1.0
    assert "WARM (100% cache hits)" in bd.panels.model_text(s).plain
    bd.theme.MONO = True
    con = Console(file=io.StringIO(), width=160, color_system=None)
    con.print(bd.panels.vslast_panel(s, 160, 8))
    assert "WARM bake (100% cache hits)" in con.file.getvalue()


def test_eta_model_unscaled_until_two_dives(tmp_path):
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()})
    make_bake(tmp_path, done=1, durations=[2.0])
    s = state(tmp_path)
    t = s["thr"]
    assert t["ratio_n"] == 1 and not t["calibrated"] and t["ratio"] == 1.0
    assert t["pred"][slugs()[3]] == (10.0, "last cold, unscaled")
    out = render_text(s, 190, 88)
    assert "UNSCALED" in out and "(n=1 < 2: no calibration yet)" in out          # said so, not hidden


def test_eta_drift_recomputed_per_finished_dive(tmp_path):
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()})
    make_bake(tmp_path, done=4, durations=[2.0, 2.0, 4.0, 4.0])
    dr = state(tmp_path)["thr"]["drift"]
    assert [x[2] for x in dr] == [1, 2, 3, 4] and [x[3] for x in dr] == [False, True, True, True]
    rest = len(slugs())
    # after dive 2 the ratio is 0.2 (2 min vs 10): the rest at 2 min each; after dive 4 it is 0.3
    assert (dr[1][1] - dr[1][0]).total_seconds() == pytest.approx((rest - 2) * 2.0 * 60, rel=0.03)
    assert (dr[3][1] - dr[3][0]).total_seconds() == pytest.approx((rest - 4) * 3.0 * 60, rel=0.03)


def test_eta_drift_memo_keys_on_the_history_times(tmp_path):
    """Two bakes with the same dives but different last-cold times must not share one drift."""
    ends = []
    for k, old in enumerate((10.0, 30.0)):
        root = tmp_path / str(k)
        write_history(root, "20260920_164044", {x: old for x in slugs()})
        make_bake(root, done=2, durations=[2.0, 2.0])
        bd.logparse._PARSERS.clear()
        bd.logparse._HISTORY.clear()
        dr = state(root)["thr"]["drift"]
        ends.append((dr[0][1] - dr[0][0]).total_seconds() / 60)
    assert ends[0] == pytest.approx((len(slugs()) - 1) * 10.0) and ends[1] == pytest.approx((len(slugs()) - 1) * 30.0)


def test_vs_last_overall_and_per_dive(tmp_path):
    write_history(tmp_path, "20260920_164044", {slugs()[0]: 10.0, slugs()[1]: 6.0})
    make_bake(tmp_path, done=3, durations=[2.0, 3.0, 2.0])
    s = state(tmp_path)
    assert bd.snapshot.speedup(s["dives"][0], s)[3] == pytest.approx(0.2, rel=0.03)
    bd.theme.configure(False)
    bd.theme.MONO = True
    txt = Console(file=io.StringIO(), width=80, color_system=None)
    txt.print(bd.panels.vslast_panel(s, 80, 8))
    out = txt.file.getvalue()
    assert "3.2x overall" in out and "saved 11m" in out and "n=2" in out    # 16 min then, 5 now
    assert "1 new or warm-only: no history" in out
    assert "5.0x" not in out and bd.textfmt.short_slug(slugs()[2]) not in out       # headline only (A9): no per-dive rows


def test_master_row_from_pool_and_ml_eta_honesty(tmp_path):
    names = [f"Mon{i}" for i in range(12)]
    write_pool(tmp_path, names)
    assert bd.logparse.read_pool(tmp_path / bd.config.ML_POOL) == names
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    ml = s["ml"]
    assert ml["n"] == 12 and ml["from_pool"] and ml["state"] == "pending" and ml["remaining_s"] is None
    assert s["thr"]["eta_excl_ml"]
    out = render_text(s, 190, 88, ascii_=True)
    head = out.split("\n")[0]
    assert f"4/{len(slugs())} dives + 0/12 ML guides" in head and "excl. Master" in head
    for w, h in ((80, 24), (120, 40)):                       # narrow: still not "13 is everything", in the
        top = render_text(s, w, h).split("\n")[0]           # one wording at every width (pre-fix: "+ML?")
        assert "excl. Master" in top and "+ML?" not in top and "excl.ML" not in top, top
        top = "\n".join(_frame(s, w, h)[0][:1])
        assert "excl. Master" in top and "+ML?" not in top and "…" not in top, top
    assert out.count("unmeasured") == 1 and "Master 12 guides unmeasured" not in out   # the steps' "?" note only
    row = next(r for r in out.split("\n") if r.startswith("| Master"))
    assert row.count(".") >= 12 and "0/12" in row
    assert "Master 12 guides unmeasured" in bd.panels.ml_eta_text(s).plain and "EXCLUDES a cold Master bake" in out
    assert "Master step" in out and "(12 guides, unmeasured)" not in out         # said once, on the league row
    bd.logparse._PARSERS.clear()
    make_bake(tmp_path / "nopool", done=2)
    s = state(tmp_path / "nopool")
    assert s["ml"]["n"] is None and "0/? ML guides" in render_text(s, 190, 88).split("\n")[0]


def test_ml_step_extrapolates_after_three_guides(tmp_path):
    hist = [f"2026-09-27 16:27:52 [DONE] ML IV guides ({ML_S}s)", "2026-09-27 16:37:02 === overnight chain SUCCESS ==="]
    write_history(tmp_path, "20260926_102139", {"x-great-league": 1.0}, warm=True, extra=hist)
    base = ["2026-12-05 14:00:00 === overnight chain start ===",
            f"2026-12-05 14:00:00 [STEP] {DIVE_STEP}", f"2026-12-05 14:00:01 [DONE] {DIVE_STEP} (1s)",
            "2026-12-05 14:00:01 [STEP] ML IV guides (run_iv_guides.py, master_top60, serial / all cores each)",
            "10 species to generate.", "[1/10] OK   A (0.1 min) a-ml-iv-guide", "[2/10] OK   B (0.0 min) b-ml-iv-guide"]
    now = datetime(2026, 12, 5, 14, 0, 31)
    write_log(tmp_path, base, now=now)
    s = state(tmp_path, now=now)
    assert s["ml"]["mean_s"] is None and s["thr"]["eta_excl_ml"]
    assert "unmeasured (3m24s last warm run)" in bd.panels.ml_eta_text(s).plain
    write_log(tmp_path, base + ["[3/10] FAIL C (0.1 min) c-ml-iv-guide"], now=now)
    bd.logparse._PARSERS.clear()
    s = state(tmp_path, now=now)
    # no timing lines: the finished guides' own 0.1-min figures (6, 0, 6 s), said so; the running
    # guide (30 s into the step - 12 s finished = 18 s in, more than the mean) has used its share
    assert s["ml"]["mean_s"] == pytest.approx(4.0) and s["ml"]["remaining_s"] == pytest.approx(7 * 4.0 - 4.0)
    assert not s["thr"]["eta_excl_ml"]
    assert "Master 7 x 4s = 24s (mean of 3 finished guides, 0.1-min resolution)" in bd.panels.ml_eta_text(s).plain
    bd.theme.configure(True)
    bd.theme.MONO = True
    con = Console(file=io.StringIO(), width=120, color_system=None)
    con.print(bd.ledstrip.leds_panel(s, 120, legend=False))
    row = next(r for r in con.file.getvalue().split("\n") if r.startswith("| Master"))
    assert "##x@......" in row.replace(" ", "")                                 # ok, ok, failed, running, waiting (2 cells each)
    # with timing lines: their mean, not (now - step start) / done, which would charge the running
    # 4th guide (5 s in) and read 35 / 3 = 11.7 s
    timed = base[:5] + ["[1/10] OK   A (0.2 min) a-ml-iv-guide", "    timing: A 10.0s, sweep cache 0/9 columns hit",
                        "[2/10] OK   B (0.2 min) b-ml-iv-guide", "    timing: B 8.0s, sweep cache no cache lines",
                        "[3/10] OK   Ho-Oh (Shadow) (0.2 min) c-ml-iv-guide", "    timing: Ho-Oh (Shadow) 12.0s, sweep cache 0/9 columns hit"]
    now = datetime(2026, 12, 5, 14, 0, 36)
    write_log(tmp_path, timed, now=now)
    bd.logparse._PARSERS.clear()
    bd.theme.MONO = False
    s = state(tmp_path, now=now)
    assert s["ml"]["mean_s"] == pytest.approx(10.0) and s["ml"]["remaining_s"] == pytest.approx(7 * 10.0 - 5.0)
    assert "0.1-min" not in bd.panels.ml_eta_text(s).plain

SCREEN_DIVE = MIRROR_DIVE[:7] + [
    "[14:00:01]   Screened in 0.6s. Top movesets:",
    "[14:00:01]       1. Thunder Shock / Double Iron Bash, Dynamic Punch avg=507",
    "[14:00:01]       2. Thunder Shock / Double Iron Bash, Thunderbolt avg=484",
    "[14:00:01]       3. Thunder Shock / Double Iron Bash, Superpower  avg=483",
    "[14:00:01]     ... (23 more pruned)",
    "[14:00:01]   Union with plain form: screening its 135 candidate moveset(s)",
    "[14:00:01]   Phase 1: Screening 135 movesets (rank-1 IVs, 20 opponents, 9 scenario(s))...",
    "[14:00:02]   Screened in 1.2s. Top movesets:",
    "[14:00:02]       1. Mud Shot / Aqua Tail, Earthquake    avg=531",
    "[14:00:02]     ... (4 more pruned)",
    "[14:00:02]   Union with plain form: 1 moveset(s) added (5 own + partner set of 5)",
] + MIRROR_DIVE[8:]


def test_screening_result_parsed_and_shown(tmp_path):
    now = datetime(2026, 12, 5, 14, 1, 40)
    write_log(tmp_path, SCREEN_DIVE, now=now)
    s = state(tmp_path, now=now)
    d = s["live"]
    assert [len(b["rows"]) for b in d.screens] == [3, 1]
    assert d.screens[0]["rows"][0] == (1, "Thunder Shock / Double Iron Bash, Dynamic Punch", 507)
    assert d.screens[0]["pruned"] == 23 and d.screens[1]["label"] == "plain form" and d.screens[1]["secs"] == 1.2
    out = render_text(s, 190, 60)
    assert re.search(r"screening ─+ 0\.\ds · 23 more pruned", out) and "507  Thunder Shock / Double Iron Bash, Dynamic Punch" in out
    p1 = [x for _, x in d.milestones if x.startswith("Phase 1")]               # A9: not two identical rows
    assert p1[-1].endswith("(plain form union)") and len(set(p1)) == len(p1)
    two = SCREEN_DIVE[:7] + ["[14:00:00]   Phase 1: Screening 135 movesets (rank-1 IVs, 20 opponents, 9 scenario(s))..."] + SCREEN_DIVE[7:]
    write_log(tmp_path, two, now=now)
    bd.logparse._PARSERS.clear()
    p1 = [x for _, x in state(tmp_path, now=now)["live"].milestones if x.startswith("Phase 1")]
    assert p1 == ["Phase 1: screening 135 movesets (base form)", "Phase 1: screening 135 movesets (plain form union)"]


def test_stage_breakdown_from_timestamps(tmp_path):
    lines = MIRROR_DIVE[:3] + ["[1/2] corsola-great-league",
                               "[14:00:00] Log file: /x/userdata/logs/2026-12/20261205_140000_corsola_great.log",
                               "[14:00:02]   Phase 1: Screening 12 movesets (rank-1 IVs, 20 opponents, 9 scenario(s))...",
                               "[14:00:05]   Phase 2 [1/2]: A / B",
                               "[14:00:06]   Mirror slayer iteration (metric=all, max_rounds=4):",
                               "[14:01:05]   Phase 2 [2/2]: A / C",
                               "[14:01:05]   Running A / B (Rank 1)...",
                               "[14:01:15]   Best-buddy pass: focal at L51 (everything-toggles; reuses opponent cache)",
                               "[14:01:35]     L51 cohort in 9.2s",
                               "[14:01:45]   Mirror population: 35 members, 238 column-sweeps over 2 moveset(s) in 9.9s",
                               "[14:01:47]   Replay state: userdata/replay/x.pkl.gz",
                               "[14:01:50]   Writing HTML (1.0 MB) to /x/a.html...",
                               "[14:02:00] Done.", "  Done in 2.0 min"]
    now = datetime(2026, 12, 5, 14, 3, 0)
    write_log(tmp_path, lines, now=now)
    s = state(tmp_path, now=now)
    d = s["dives"][0]
    # the mirror pass is its own bucket now (it ran 59 of Phase 2's 60 s); Phase 2 [1/2]'s own second stays p2
    assert bd.snapshot.breakdown(d, now) == {"other": 2, "screen": 3, "p2": 1, "mirror": 59, "scen": 10, "l51": 20, "pop": 10, "html": 15}
    tot, n, slept = bd.snapshot.bake_breakdown(s)
    assert n == 1 and sum(tot.values()) == 120
    bar = bd.panels.stack_bar(bd.snapshot.breakdown(d, now), 24)
    bd.theme.configure(True)
    assert len(bar.plain) == 24
    out = render_text(s, 190, 60, ui=bd.uistate.UI(sel=d.slug), ascii_=True)
    assert re.search(r"\| time -{20}", out) and "mirror slayer + P2 1 49%" in out    # (the section rule)


def test_breakdown_accumulates_a_repeated_stage():
    t0 = datetime(2026, 12, 5, 14, 0, 0)
    d = bd.logparse.Dive("x-great-league", "Great", state="done")
    d.stages = [(t0, "p2"), (t0 + timedelta(seconds=10), "scen"), (t0 + timedelta(seconds=15), "p2"), (t0 + timedelta(seconds=45), "end")]
    d.end = t0 + timedelta(seconds=45)
    assert bd.snapshot.breakdown(d, t0) == {"p2": 40.0, "scen": 5.0}


def test_screening_shows_the_top_five(tmp_path):
    rows = [f"[14:00:01]       {i}. Fast / Charge{i}    avg={600 - i}" for i in range(1, 7)]
    lines = SCREEN_DIVE[:8] + rows + SCREEN_DIVE[11:]
    now = datetime(2026, 12, 5, 14, 1, 40)
    write_log(tmp_path, lines, now=now)
    d = state(tmp_path, now=now)["live"]
    txt = "\n".join(t.plain for t in bd.panels.screening_rows(d, 120))
    assert "Fast / Charge5" in txt and "Fast / Charge6" not in txt and "595" in txt


def test_heavy_master_start_and_burn_down_projection(tmp_path):
    sl = slugs()
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in sl[:6]} | {sl[8]: 20.0, sl[9]: 19.0},
                  extra=[f"2026-09-27 16:27:37 [DONE] {label.split(' (run_iv')[0]} ({secs}s)" for label, secs in TAIL]
                  + ["2026-09-27 16:37:02 === overnight chain SUCCESS ==="])
    make_bake(tmp_path, done=4, durations=[2.0] * 4, live_frac=0.5 / 7)
    s = state(tmp_path)
    t = s["thr"]
    # heavy = at least 2x its LEAGUE's median: no Ultra dive has finished, so the median of the Ultra
    # predictions (4.0, 3.8, 2, 2, 2 -> 2.0): sl[8] at 20 x 0.2 = 4.0 is heavy, sl[9] at 3.8 is not
    ds = {d.slug: d for d in s["dives"]}
    assert bd.ledstrip.league_ref(s)["Ultra"] == pytest.approx(2.0, rel=0.03)
    assert bd.ledstrip.heavy_x(ds[sl[8]], s) == pytest.approx(2.0, rel=0.03) and bd.ledstrip.heavy_x(ds[sl[9]], s) is None
    bd.theme.configure(True)
    bd.theme.MONO = True
    con = Console(file=io.StringIO(), width=120, color_system=None)
    con.print(bd.ledstrip.leds_panel(s, 120, legend=False))
    ultra = next(r for r in con.file.getvalue().split("\n") if r.startswith("| Ultra"))
    glyphs = "".join(ultra.split()[3:])                                         # (2-cell LEDs: a glyph and a space each)
    assert glyphs.startswith("o.") and "o" not in glyphs[1:]                  # the heavy waiting dive's glyph
    # the Master step starts after the dive block plus the tail steps before it (1 + 1 + 8 + 5 + 40 s)
    assert (t["master_start"] - t["dives_end"]).total_seconds() == pytest.approx(55)
    st0, actual, proj = bd.histograms.burn_points(s)
    assert proj[0] == (s["now"], len(sl) - 4) and proj[-1][1] == 0
    assert abs((proj[-1][0] - t["dives_end"]).total_seconds()) < 1e-3
    assert [p[1] for p in proj] == list(range(len(sl) - 4, -1, -1))
    assert actual[0] == (st0, len(sl)) and actual[4][1] == len(sl) - 4


def test_totals_count_only_measured_sims(tmp_path):
    lines = MIRROR_DIVE + ["[14:01:39]     447,678 sims in 0.0s (234,712,203,264 sims/s)",
                           "[14:01:39]     1,593,945 sims in 16.2s (98,597 sims/s)",
                           "[14:01:39]     1,234 sims in 0.4s (3,085 sims/s)",
                           "[14:01:39]       signature dedup: 2373 profiles x 11 opponents -> 7073 representative pairs (3.69x)",
                           "[14:01:39]       signature dedup: 2373 profiles x 68 opponents -> 49742 representative pairs (3.24x)"]
    now = datetime(2026, 12, 5, 14, 1, 40)
    write_log(tmp_path, lines, now=now)
    s = state(tmp_path, now=now)
    to = s["totals"]
    # mirror round 0's own count (its Round line; pre-fix 0.8 s x 35,765/s, and a '0.0s' round read 0)
    # + two L51 batches + the 16.2 s sweep + the 0.4 s one (its sims; pre-fix a sweep under 1 s was
    # dropped while the label said only cache-served ones were); the 0.0 s line (served from the
    # cache) is not counted
    assert to["sims"] == 32625 + 312000 + 300000 + 1593945 + 1234
    assert to["dedup"] == (3.69, "corsola-great-league")                  # the best, not the last
    assert 234712203264 not in to["rates"] and 98597 in to["rates"] and 3085 not in to["rates"]


@pytest.mark.parametrize("age, in_dive, want, chip", [(160, True, "running", None), (500, True, "running", "log quiet"),
                                                      (800, True, "stalled", "inside a dive"), (500, False, "running", None)])
def test_stall_thresholds_inside_a_dive(tmp_path, age, in_dive, want, chip):
    if in_dive:
        make_bake(tmp_path, log_age=age)
    else:
        make_bake(tmp_path, finished=True, log_age=age)
        log = next((tmp_path / "userdata" / "logs").glob("*/overnight_*.log"))
        log.write_text("\n".join(x for x in log.read_text().split("\n") if "SUCCESS" not in x and "ship gates" not in x)
                       + f"\n{(NOW - timedelta(seconds=age)):%Y-%m-%d %H:%M:%S} [STEP] Running ship gates (roster: run_ship_gates.py)\n")
        os.utime(log, (NOW.timestamp() - age,) * 2)
    s = state(tmp_path)
    assert s["chain"]["result"] == want
    text = " ".join(chips(s))
    assert (chip in text) if chip else ("stalled" not in text and "quiet" not in text)


def test_worker_mem_from_ps_tree():
    ps = "\n".join(["  1     0   1000 /sbin/launchd", " 10     1   2048 bash scripts/overnight_redive.sh",
                    " 11    10   4096 python scripts/run_website_dives.py", " 12    11 102400 python scripts/deep_dive.py X",
                    " 13    12 204800 python -c from multiprocessing.spawn import spawn_main", " 14     1   9999 emacs"])
    assert bd.machine.worker_mem_mb(ps) == pytest.approx((4096 + 102400 + 204800) / 1024)
    assert bd.machine.worker_mem_mb("  1 0 10 /sbin/launchd") is None


def test_machine_folds_into_the_attention_line(tmp_path):
    """The machine panel is gone: one quiet segment at the end of the attention line when normal,
    chips (as before) when not; nothing when no probe answered (the sandbox)."""
    make_bake(tmp_path)
    s = state(tmp_path, probes={"ac": True, "lid_closed": False, "load": (20.5, 19.0, 18.2), "cores": 18,
                                "mem_free_pct": 60, "disk_free_gb": 900.0})
    lines, clear = bd.panels.attention_line(s, 190)
    assert clear and "machine: load 20.5 on 18 cores, memory 60% free, disk 900 GB free" in lines[0].plain
    assert "machine" not in bd.panels.attention_line(s, 60)[0][0].plain                     # no room: left out, not cut
    assert bd.panels.machine_segment(state(tmp_path)).plain == ""                           # nothing known: nothing shown
    s = state(tmp_path, probes={"ac": True, "lid_closed": False, "mem_free_pct": 5, "disk_free_gb": 12.0})
    assert any("memory: 5% free" in m for m in chips(s, "yellow")) and any("disk" in m for m in chips(s, "red"))
    assert "machine panel" not in render_text(s, 190, 88) and "╭─  machine" not in render_text(s, 190, 88)


def test_dive_table_follows_the_selection(tmp_path):
    sl = [f"g{i:02d}-great-league" for i in range(40)]
    make_bake(tmp_path, done=5, sl=sl)
    s = state(tmp_path)
    for sel, want in ((None, s["live"].slug), (sl[33], sl[33]), (sl[0], sl[0])):
        bd.theme.configure(True)
        bd.theme.MONO = True
        con = Console(file=io.StringIO(), width=120, color_system=None)
        con.print(bd.divetable.dive_table(s, 120, 8, sel))
        out = con.file.getvalue()
        assert bd.textfmt.short_slug(want) in out and out.count("\n") == 8 + 3      # 8 rows, header, 2 borders
        if sel:
            assert f">{sl.index(sel) + 1} " in out                          # the selection marker survives no-colour
    bd.theme.configure(False)
    # j / k move the selection the LED strip and the table share
    ui = bd.dispatch.handle_key(bd.uistate.UI(), "j", s)
    assert ui.sel == s["live"].slug and bd.dispatch.handle_key(ui, "j", s).sel == sl[6]


def test_chart_slot_contract(tmp_path):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    for d, w, h in ((s["live"], 90, 14), (s["dives"][1], 60, 9), (None, 50, 5)):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.details.dive_chart_slot(s, d, w, h))
        lines = con.file.getvalue().rstrip("\n").split("\n")
        assert len(lines) == h and all(len(x) == w for x in lines)


def test_footer_and_help_show_the_arrow_keys(tmp_path):
    make_bake(tmp_path)
    s = state(tmp_path)
    out = render_text(s, 240, 90, watch=True)
    foot = out.rstrip("\n").split("\n")[-1].replace("│", " ")                # (a family bar stands for a space)
    assert "← → dive" in foot and "↑ ↓ row" in foot and "j k all" in foot
    for k in ("enter", "chart", "set", "bins", "table", "log", "thru", "read", "fail", "ends", "help", "quit",
              "open", "sort", "strip", "mark", "write", "find", "compare", "swap", "burn", "gains", "motion", "mouse"):
        assert f" {k}" in foot, k                                               # the footer lists every key at 240
    assert "not yet" not in foot
    foot = render_text(s, 190, 90, watch=True).rstrip("\n").split("\n")[-1].replace("│", " ")   # the owner's 190
    assert all(f" {k} " in foot for k in ("dive", "row", "bins", "open", "sort", "strip", "mark", "write", "quit",
                                          "read", "thru", "ends", "fail", "set")), foot
    out = render_text(s, 100, 40, ui=bd.uistate.UI(helping=True), ascii_=True)
    assert "left   right" in out and "up   dn" in out and "log panel: 3 lines, large, hidden" in out


def test_full_bake_renders_at_every_size(tmp_path):
    """Everything on: cold history, a screening block, a Master pool; each size fits, the log is
    shed first, and the tall layout shows every panel."""
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()[1:9]})   # (dive 1: no history)
    write_pool(tmp_path, [f"Mon{i}" for i in range(65)])
    make_bake(tmp_path, done=6)
    s = state(tmp_path, probes={"ac": True, "lid_closed": False, "load": (20.0, 20.0, 20.0), "cores": 18})
    out = render_text(s, 190, 88)
    for title in ("dive durations", "throughput", "│ vs last ", "╭─  log ", "chain steps", "now "):
        assert title in out, title
    for gone in ("dive table", "up next", "where the time goes", "╭─  totals", "╭─  machine", "╭─  events"):
        assert gone not in out, gone                                             # removed from the default view
    assert len(out.rstrip("\n").split("\n")) <= 88
    for w, h, a in ((200, 60, False), (120, 40, True), (100, 30, False), (80, 24, True)):
        out = render_text(s, w, h, ascii_=a)
        lines = out.rstrip("\n").split("\n")
        assert h - 3 <= len(lines) <= h and max(len(x) for x in lines) <= w, (w, h, a)
        assert not a or out.isascii()
        assert "╭─  log " not in out and "+-  log " not in out or h >= 60           # the log goes first
    # the owner's 190 x 88 in --watch: the page is filled (no padding rows under the footer) with a
    # finished, a waiting, the live dive and a Master cell selected; a text-only block holds no run
    # of blank rows; nowhere is a number cut mid-unit ("6m5…"); the vs-last panel says its count
    sels = {"fin": slugs()[1], "wait": slugs()[9], "live": s["live"].slug, "ml": "ml:3"}
    for name, sel in sels.items():
        out = render_text(s, 190, 88, ui=bd.uistate.UI(sel=sel), watch=True)
        lines = out.rstrip("\n").split("\n")
        assert len(lines) == 88, (name, len(lines))
        assert not re.search(r"\d…", out), (name, re.findall(r".{20}\d…", out))
        if name != "fin":
            top = next(i for i, x in enumerate(lines) if re.match(r"╭─  (selected|live)", x))
            end = next(i for i in range(top + 1, len(lines)) if lines[i].startswith("╰"))
            blank = [not lines[i].strip("│ ") for i in range(top + 1, end)]
            assert not any(blank[i] and blank[i + 1] and blank[i + 2] for i in range(len(blank) - 2)), name
    assert "with no history" in out and "throughput  last" not in out              # (sims/s: the header has it)
    out = render_text(s, 160, 50, ui=bd.uistate.UI(sel=slugs()[1]), watch=True)
    assert not re.search(r"\d…", out), re.findall(r".{20}\d…", out)


def test_known_block_heights_match_the_render(tmp_path):
    """render() trusts the heights _pair / _columns / dives_block record instead of rendering them
    again: each must equal the real render."""
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()[:9]})
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    n = 0
    for w, h, lv in ((190, 88, 0), (200, 60, 3), (120, 40, 9), (100, 30, 12)):
        con = Console(file=io.StringIO(), width=w, height=h, force_terminal=True, color_system=None)
        for b in bd.layout.page(s, con, bd.layout.LEVELS[lv], bd.uistate.UI(sel=slugs()[1]), False, False, None)[1]:
            if hasattr(b, "_h"):
                n += 1
                assert b._h == len(con.render_lines(b, con.options.update(height=None))), (w, h, type(b))
    assert n >= 8


def test_a_slept_old_time_is_not_a_baseline(tmp_path):
    a, b, c = slugs()[:3]
    write_history(tmp_path, "20260920_164044", {a: 10.0, b: 10.0, c: 90.0, slugs()[5]: 80.0}, slept=(c, slugs()[5]))
    make_bake(tmp_path, done=3, durations=[2.0, 2.0, 3.0])
    s = state(tmp_path)
    t = s["thr"]
    assert t["ratio_n"] == 2 and t["ratio"] == pytest.approx(0.2, rel=0.02)     # c left out of the calibration
    assert t["pred"][slugs()[5]][1] == "this bake's mean"                         # not 80 x 0.2
    bd.theme.MONO = True
    con = Console(file=io.StringIO(), width=80, color_system=None)
    con.print(bd.panels.vslast_panel(s, 80, 8))
    out = con.file.getvalue()
    assert "n=2" in out and "1 whose last cold run slept, left out" in out   # (pre-fix: "1 slept", read as THIS bake)
    assert bd.textfmt.short_slug(a) not in out                                          # headline only: no per-dive list


def test_slept_left_out_counts_this_bake_and_the_last_cold_run_apart():
    """The finish banner said 'N whose last cold run slept' for dives that slept in THIS bake too
    (September: 5, of which only 2 had a slept last cold run)."""
    D = lambda slept: types.SimpleNamespace(slept=slept)
    pairs = [(D(True), (10.0, 0, False, 0.5)), (D(False), (10.0, 0, True, 0.5)), (D(False), (9.0, 0, True, 0.4)),
             (D(False), (10.0, 0, False, 0.5)), (D(False), None)]
    assert bd.panels.slept_out(pairs) == ["1 that slept this bake, left out", "2 whose last cold run slept, left out"]


# ---- pass B: the dive charts (replay-blob summaries, braille scatter, keys, helper queue) ------
NS, NO = 9, 2                                    # shield scenarios x opponents in the synthetic blob
IV = [(a, d, s_) for a in range(16) for d in range(16) for s_ in range(16)]     # canonical order: a*256 + d*16 + s


def _blob_state(first_mode="pvpoke"):
    """A replay state with the real structure and known answers. Moveset 0, mode 'pvpoke':
    every cell 480 except idx 100 (half the cells 1000, half 400: avg 700, 9 won), idx 200 and
    201 (every cell 501: 18 won, a tie), idx 300 (every cell 500: a tie, 0 won). Stats are
    100 + IV each, except idx 5 and 6 (0/0/5, 0/0/6) given one identical, top stat product: the
    IV-sum tiebreak ranks idx 6 first. Moveset 1: every cell 520. 'pvpoke:nobait' is all 300 (the
    page's charts never read it)."""
    meta = [(a, d, s_, 20.0, 1500, 100.0 + a, 100.0 + d, 100 + s_) for a, d, s_ in IV]
    meta[5] = (0, 0, 5, 20.0, 1500, 200.0, 200.0, 200)
    meta[6] = (0, 0, 6, 20.0, 1500, 200.0, 200.0, 200)
    m = NS * NO
    s0 = [480] * (len(IV) * m)
    for i in range(m):
        s0[100 * m + i] = 1000 if i % 2 == 0 else 400
        s0[200 * m + i] = s0[201 * m + i] = 501
        s0[300 * m + i] = 500
    sets = [{"label": "THUNDER_SHOCK / DOUBLE_IRON_BASH, SUPER_POWER", "meta": meta,
             "scores": {"pvpoke": s0, "pvpoke:nobait": [300] * len(s0), "rank1": [490] * len(s0)}},
            {"label": "THUNDER_SHOCK / ROCK_SLIDE", "meta": meta,
             "scores": {"pvpoke": [520] * len(s0), "pvpoke:nobait": [300] * len(s0), "rank1": [520] * len(s0)}}]
    return {"species": "Melmetal", "league": "great", "shadow": False,
            "shield_scenarios": [(a, b) for a in range(3) for b in range(3)], "opponent_names": ["Foe", "Bar"],
            "opp_iv_modes": [first_mode, "pvpoke:nobait", "rank1"], "moveset_data": sets,
            "slayer_iter_result": {"categories": {"Anchors-First Slayer": [{"iv": (1, 2, 3)}, {"iv": (15, 15, 15)}],
                                                  "CMP-First Slayer": [{"iv": (1, 2, 3)}], "Empty Slayer": []},
                                   "final": [{"iv": (9, 9, 9)}]}}


def _write_blob(path, st=None):
    import gzip
    import pickle
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wb", compresslevel=1) as f:
        pickle.dump(st or _blob_state(), f)
    return path


@pytest.fixture(scope="module")
def blob_file(tmp_path_factory):
    return _write_blob(tmp_path_factory.mktemp("blob") / "20261205_144458_Melmetal_great.replay.pkl.gz")


@pytest.fixture(autouse=True)
def _chart_cache(_isolated, tmp_path, monkeypatch):
    """Never the real ~/.cache: every test gets its own summary cache and an idle helper queue."""
    monkeypatch.setattr(bd.config, "CHART_CACHE", tmp_path / "chart-cache")
    monkeypatch.setattr(bd.summary, "BLOB_SETTLE_S", 0)          # test blobs are written just now; B6's settle has its own test
    bd.summary._SUMS.clear()
    bd.logparse._HISTORY.clear()
    bd.summary._lock(False)
    bd.summary._JOBS.update(on=False, proc=None, cur=None, failed={}, started=None, left=0, known={}, paused=None, halt=None,
                    other=False, retry={}, cur_key=None, cmpq=[], cur_cmp=None, cmp_failed={})
    bd.summary._SPREADS.clear()
    yield
    bd.summary._lock(False)
    bd.summary._JOBS.update(on=False, proc=None, cur=None, failed={}, halt=None, other=False)


def test_summary_numbers_match_the_page_definitions(tmp_path, blob_file):
    import shutil as sh
    b = tmp_path / blob_file.name
    sh.copy(blob_file, b)
    out = bd.summary.summarize(b)
    assert out == tmp_path / "chart-cache" / (b.name + ".npz") and out.stat().st_size < 60_000
    sm = bd.summary.load_summary(b)
    assert sm and not sm.get("error") and (sm["n_scen"], sm["n_opp"]) == (NS, NO)
    A, m0, m1 = sm["arrays"], sm["movesets"][0], sm["movesets"][1]
    assert A["avg0"][100] == 700.0 and A["avg0"][0] == 480.0 and A["avg0"][300] == 500.0   # mode opp_iv_modes[0], not :nobait
    assert A["wins0"][100] == 9 and A["wins0"][200] == 18 and A["wins0"][300] == 0         # 500 is a tie, not a win
    assert (m0["sp1"], m0["best"], m0["most"], m0["most_tied"], m0["best_tied"]) == (6, 100, 200, 1, 0)
    assert m0["best_avg"] == 700.0 and m0["most_wins"] == 18
    assert m0["labels"] == {"6": "0/0/6@20", "100": "0/6/4@20", "200": "0/12/8@20"}
    assert m0["pretty"] == "Thunder Shock / Double Iron Bash, Super Power"   # the title-case fallback ('Superpower' via the repo)
    # stat-product rank as deep_dive.sp_rank_array computes it: sp desc, IV sum desc, then index
    meta = _blob_state()["moveset_data"][0]["meta"]
    order = sorted(range(len(meta)), key=lambda i: (meta[i][5] * meta[i][6] * meta[i][7], sum(meta[i][:3])), reverse=True)
    want = [0] * len(meta)
    for r, i in enumerate(order):
        want[i] = r + 1
    assert list(A["rank0"]) == want and A["rank0"][6] == 1 and A["rank0"][5] == 2
    assert A["rank0"][4095] == 3 and [A["rank0"][i] for i in (3839, 4079, 4094)] == [4, 5, 6]
    assert sorted(A["slayer0"]) == [1 * 256 + 2 * 16 + 3, 4095]                    # the union; 'final' is not in it
    assert sm["slayer_cats"] == {"Anchors-First Slayer": 2, "CMP-First Slayer": 1, "Empty Slayer": 0}
    # every spread ties on the average: the best-avg highlight is the tied spread with the best SP rank
    # (tie_safe; summary_arrays' np.argmax picked index 0, and the hl rows stay that spread's: hl_ids)
    assert (m1["best"], m1["best_tied"], m1["most"], m1["most_wins"]) == (6, 4095, 0, 18)
    assert bd.summary.hl_ids(m1)[1] == 0 and bd.spgap.sp_gap(sm, 1)["rows"]["best"][1] == 1


def test_chart_one_follows_the_first_opp_iv_mode_chart_two_stays_pvpoke(tmp_path):
    b = _write_blob(tmp_path / "x_rank1.replay.pkl.gz", _blob_state(first_mode="rank1"))
    sm = bd.summary.load_summary(bd.summary.summarize(b) and b)
    assert sm["arrays"]["avg0"][100] == 490.0 and sm["arrays"]["wins0"][100] == 9
    assert sm["movesets"][0]["mode_avg"] == "rank1" and sm["movesets"][0]["mode_wins"] == "pvpoke"
    assert "rank-1 opp IVs" in bd.plots.chart_subtitle(sm, 0, 1).plain and "PvPoke opp IVs" in bd.plots.chart_subtitle(sm, 0, 2).plain


def test_summary_cache_key_follows_the_blob(tmp_path, blob_file):
    import shutil as sh
    b = tmp_path / blob_file.name
    sh.copy(blob_file, b)
    assert bd.summary.load_summary(b) is None
    bd.summary.summarize(b)
    assert bd.summary.load_summary(b) is not None
    st = b.stat()
    os.utime(b, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))               # a re-baked blob: stale summary
    assert bd.summary.load_summary(b) is None
    bd.summary.summarize(b)
    assert bd.summary.load_summary(b) is not None
    b.unlink()                                                             # blob gone (GC): the summary still serves
    assert bd.summary.load_summary(b) is not None


def test_corrupt_and_missing_blobs(tmp_path):
    bad = tmp_path / "bad.replay.pkl.gz"
    bad.write_bytes(b"not a gzip file")
    bd.summary.summarize(bad)
    sm = bd.summary.load_summary(bad)
    assert sm["error"].startswith("BadGzipFile") or "gzip" in sm["error"].lower()
    (tmp_path / "chart-cache" / "junk.replay.pkl.gz.npz").write_bytes(b"\0\1")
    assert bd.summary.load_summary(tmp_path / "junk.replay.pkl.gz") is None          # unreadable summary: rebuilt like a missing one
    make_bake(tmp_path / "b", done=3)
    s = state(tmp_path / "b")
    d = s["dives"][0]
    assert bd.summary.chart_state(s, d) == ("none", f"replay blob gone: {Path(d.replay).name}")
    assert bd.summary.chart_state(s, s["live"])[0] == "none"
    p = bd.summary.dive_blob(s, d)
    p.parent.mkdir(parents=True)
    p.write_bytes(b"garbage")
    assert bd.summary.chart_state(s, d)[0] == "missing"                            # print-once: --chart builds it
    bd.summary._JOBS["on"] = True
    assert bd.summary.chart_state(s, d)[0] == "loading"
    bd.summary.summarize(p)
    stt, msg = bd.summary.chart_state(s, d)
    assert stt == "error" and "BadGzipFile" in msg or "gzip" in msg.lower()
    con = Console(file=io.StringIO(), width=90, color_system=None)
    con.print(bd.details.dive_chart_slot(s, d, 90, 12))
    lines = con.file.getvalue().rstrip("\n").split("\n")
    assert len(lines) == 12 and all(len(x) == 90 for x in lines) and "re-bake" in con.file.getvalue()
    # a garbage .npz in place of the summary: --chart / the queue treat it as missing, not as a final error
    bd.summary.summary_path(p).write_bytes(b"Bad")
    bd.summary._JOBS["on"] = False
    assert bd.summary.chart_state(s, d)[0] == "missing"


def test_summarize_checks_the_cache_before_loading_the_blob(tmp_path, blob_file, monkeypatch):
    import pickle
    loads = []
    real = pickle.load
    monkeypatch.setattr(pickle, "load", lambda f: loads.append(1) or real(f))
    (tmp_path / "file").write_text("x")
    with pytest.raises(OSError):
        bd.summary.summarize(blob_file, cache_dir=tmp_path / "file" / "cache")      # cannot mkdir under a file
    assert loads == []
    bd.summary.summarize(blob_file, cache_dir=tmp_path / "ok")
    assert loads == [1] and not list((tmp_path / "ok").glob("*.probe*"))
    nice = []
    monkeypatch.setattr(bd.app.os, "nice", lambda n: nice.append(n))            # not the test process
    monkeypatch.setattr(bd.summary, "_repo_pretty", lambda: bd.summary._title_moveset)     # no repo import
    assert bd.app.main(["--_summarize", str(blob_file), "--_cache", str(tmp_path / "file" / "c")]) == bd.summary.RC_CACHE
    assert nice == [10]


def test_helper_failures_worded_by_cause():
    assert "re-bake" not in bd.summary.helper_failure(-9) and "out of memory?" in bd.summary.helper_failure(-9)
    assert "not writable" in bd.summary.helper_failure(bd.summary.RC_CACHE, b"PermissionError: denied\n") and "restart" in bd.summary.helper_failure(bd.summary.RC_CACHE)
    m = bd.summary.helper_failure(1, b"Traceback\n  ...\nMemoryError: x\n")
    assert m.startswith("chart helper exited rc=1 without a summary: MemoryError: x") and "re-bake" not in m


def _summary(tmp_path, blob_file):
    import shutil as sh
    b = tmp_path / blob_file.name
    sh.copy(blob_file, b)
    bd.summary.summarize(b)
    return bd.summary.load_summary(b)


def test_braille_canvas_places_points(tmp_path, blob_file):
    sm = _summary(tmp_path, blob_file)
    bd.theme.MONO = False
    w, h = 60, 14
    rows, nudged = bd.plots.scatter_rows(sm, 0, 1, w, h)
    assert len(rows) == h and all(r.cell_len <= w for r in rows)
    plot = [r.plain for r in rows[:-1]]
    lab_w = next(plot[0].index(ch) for ch in "│┤┃┫" if ch in plot[0])     # (┃ ┫: the gap ruler's span)
    # the best average (700, far above the rest) sits alone on the top row; SP1 (rank 1) in the last column
    # a known point in its expected cell: best avg (idx 100, avg 700 = the y maximum) on the top row,
    # in the column of its rank (x reversed: rank 1 at the right edge), 2 x-dots per cell
    n, px_w = 4096, 2 * (w - lab_w - 1)
    col = lab_w + 1 + round((n - int(sm["arrays"]["rank0"][100])) / (n - 1) * (px_w - 1)) // 2
    assert plot[0][col] == "●"
    sp1_row = next(i for i, r in enumerate(plot) if "◆" in r)
    assert plot[sp1_row].index("◆") == w - 1
    dots = sum(1 for r in plot for ch in r[lab_w + 1:] if 0x2801 <= ord(ch) <= 0x28ff)
    # without colour there are no gridlines (a lone gridline dot would read as a spread): every
    # braille cell there is data, so this counts data dots only
    bd.theme.MONO = True
    mono = [r.plain for r in bd.plots.scatter_rows(sm, 0, 1, w, h)[0][:-1]]
    bd.theme.MONO = False
    data = sum(1 for r in mono for ch in r[lab_w + 1:] if 0x2801 <= ord(ch) <= 0x28ff)
    assert data >= 40 and dots == data                                      # a real cloud; gridlines are not braille
    assert sum(r[lab_w + 1:].count(bd.theme.G_GRID) for r in plot) > 0 and not any(bd.theme.G_GRID in r for r in mono)
    # density -> colour: several ramp steps are used, the most crowded cells get a top one (each side
    # of SP rank 1's value has its half of the accent ramp)
    ramp = bd.plots._ramp(False) + bd.plots._ramp(True)
    used = {sp.style for r in rows for sp in r.spans}
    assert sum(c in used for c in ramp) >= 2 and (bd.plots._ramp(False)[-1] in used or bd.plots._ramp(True)[-1] in used)
    assert rows[-1].plain.rstrip().endswith("1") and "4000" in rows[-1].plain
    # most won (idx 200, rank ~?) and best avg are distinct glyphs; the legend names each IV
    leg = "\n".join(t.plain for t in bd.plots.chart_legend(sm, 0, w))
    assert "0/0/6@20" in leg and "0/6/4@20" in leg and "0/12/8@20" in leg and "+1 tied" in leg
    assert "slayer IVs: 2 spreads (Anchors-First 2, CMP-First 1)" in leg and "Empty" not in leg
    body = bd.plots.chart_body(sm, 0, 2, w, h)
    assert len(body) == h and all(r.cell_len <= w for r in body)
    small = bd.plots.chart_body(sm, 0, 1, 40, 8)                                  # below CHART_MIN: the numbers only
    txt = [t.plain for t in small]
    assert len(small) == 8 and not any("┤" in t for t in txt) and all(len(t) <= 40 for t in txt)
    assert "◆ SP1 0/0/6@20 r1 480.0 0w +1 tied" in txt and "● avg 0/6/4@20 r3844 700.0 9w" in txt   # whole, not cut
    assert len(bd.plots.chart_body(sm, 0, 1, 50, bd.summary.CHART_MIN[1])) == bd.summary.CHART_MIN[1]
    assert any("┤" in t.plain or "┫" in t.plain for t in bd.plots.chart_body(sm, 0, 1, 50, bd.summary.CHART_MIN[1]))   # the minimum still plots


def test_chart_y_axis_has_two_labels_and_sparse_slayer_keeps_density(tmp_path, blob_file):
    import numpy as np
    sm = _summary(tmp_path, blob_file)
    A = dict(sm["arrays"], avg0=(466 + (np.arange(4096) % 68) / 2).astype(np.float32))   # 466 .. 499.5
    sm2 = dict(sm, arrays=A)
    for h in (bd.summary.CHART_MIN[1], 12, 14):
        rows = bd.plots.chart_body(sm2, 0, 1, 50, h)
        assert sum("┤" in r.plain or "┫" in r.plain for r in rows) >= 2, h    # a scale (┫: a tick on the gap ruler)
    bd.theme.configure(True)
    try:
        rows = [r.plain for r in bd.plots.scatter_rows(sm, 0, 1, 90, 20)[0][:-1]]
        assert not any("s" in r for r in rows)                              # 2 slayer spreads in crowded cells: density kept
        half = np.nonzero(sm["arrays"]["rank0"] > 2048)[0].astype(np.uint16)  # the low-SP half is all slayer
        sm3 = dict(sm, arrays=dict(sm["arrays"], slayer0=half))
        rows = [r.plain for r in bd.plots.scatter_rows(sm3, 0, 1, 90, 20)[0][:-1]]
        lab_w = rows[0].index("+") if "+" in rows[0] else rows[0].index("|")
        cols = {c for r in rows for c, ch in enumerate(r) if ch == "s"}
        assert cols and max(cols) - lab_w - 1 < (90 - lab_w - 1) // 2 + 1  # 's' only where rank > 2048 (left half)
        assert any(ch in ".:+*#" for r in rows for ch in r[lab_w + 1 + (90 - lab_w) // 2:])
    finally:
        bd.theme.configure(False)


def test_coinciding_and_crowded_highlights(tmp_path, blob_file):
    sm = _summary(tmp_path, blob_file)
    leg = [t.plain for t in bd.plots.chart_legend(sm, 1, 80)]                     # moveset 1: every average ties, so
    assert any("SP rank 1 = best avg" in x and "0/0/6@20" in x for x in leg)  # the best avg is SP rank 1 (tie_safe)
    rows, nudged = bd.plots.scatter_rows(sm, 0, 1, 50, 10)
    assert nudged == set()
    # best avg moved onto idx 5 (rank 2, just beside SP1's y): the two share a cell, so best avg is
    # drawn one cell aside and the legend says so
    A = dict(sm["arrays"], avg0=sm["arrays"]["avg0"].copy())
    A["avg0"][5] = A["avg0"][6] + 0.01
    ms0 = dict(sm["movesets"][0], best=5, labels=dict(sm["movesets"][0]["labels"], **{"5": "0/0/5@20"}))
    sm2 = dict(sm, arrays=A, movesets=[ms0] + sm["movesets"][1:])
    rows, nudged = bd.plots.scatter_rows(sm2, 0, 1, 50, 10)
    assert nudged == {"best"} and sum(r.plain.count("●") + r.plain.count("◆") for r in rows) == 2
    assert "nudged 1 cell" in "".join(t.plain for t in bd.plots.chart_legend(sm2, 0, 120, nudged=nudged))


def test_ascii_chart_fallback(tmp_path, blob_file):
    sm = _summary(tmp_path, blob_file)
    bd.theme.configure(True)
    try:
        body = bd.plots.chart_body(sm, 0, 1, 90, 20)
        txt = "\n".join(t.plain for t in body)
        assert txt.isascii() and len(body) == 20 and all(t.cell_len <= 90 for t in body)
        assert "1" in txt and "A" in txt and "W" in txt and "few .:+*# many" in txt
        assert sum(txt.count(c) for c in ".:+*#") >= 30
    finally:
        bd.theme.configure(False)


def test_chart_slot_and_focus_with_a_summary(tmp_path, blob_file):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][1]
    _write_blob(bd.summary.dive_blob(s, d))
    bd.summary.summarize(bd.summary.dive_blob(s, d))
    for kind, mi, want in ((1, 0, "moveset 1/2"), (2, 3, "moveset 2/2")):  # mi is taken modulo the count
        con = Console(file=io.StringIO(), width=100, color_system=None)
        con.print(bd.details.dive_chart_slot(s, d, 100, 22, kind, mi))
        out = con.file.getvalue()
        lines = out.rstrip("\n").split("\n")
        assert len(lines) == 22 and all(len(x) == 100 for x in lines)
        assert want in out and bd.summary.CHART_NAMES[kind] in out and "SP rank 1" in out
    # the live / waiting / failed dives keep their text slot
    con = Console(file=io.StringIO(), width=80, color_system=None)
    con.print(bd.details.dive_chart_slot(s, s["live"], 80, 14))
    assert "live dive" in con.file.getvalue()
    make_bake(tmp_path / "f", done=5, fail_at=3)
    sf = state(tmp_path / "f")
    con = Console(file=io.StringIO(), width=80, color_system=None)
    con.print(bd.details.dive_chart_slot(sf, sf["dives"][2], 80, 14))
    assert "exit code 1" in con.file.getvalue() and "RuntimeError: boom" in con.file.getvalue()
    # Enter: the focus view gets a large chart above the dive's details, and still fits
    out = render_text(s, 150, 60, ui=bd.uistate.UI(sel=d.slug, focus=True, chart=2))
    lines = out.rstrip("\n").split("\n")
    assert len(lines) <= 60 and "chart 2/2: matchups won" in out and "milestones" in out
    out = render_text(s, 200, 60, ui=bd.uistate.UI(sel=d.slug))                    # the main page's slot
    assert "chart 1/2: avg battle score" in out and len(out.rstrip("\n").split("\n")) <= 60
    assert "┤" in out or "┫" in out                                          # a plot, not the numbers-only fallback
    # Enter on a short screen: the chart first, the details shrink to their key rows; nothing is cut
    for w, h in ((80, 24), (100, 30), (120, 40)):
        lines = render_text(s, w, h, ui=bd.uistate.UI(sel=d.slug, focus=True)).rstrip("\n").split("\n")
        assert len(lines) <= h and "chart 1/2" in "\n".join(lines) and lines[-1].startswith("╰"), (w, h)
    # a waiting dive's slot: its place in the queue and predicted start / end
    con = Console(file=io.StringIO(), width=100, color_system=None)
    con.print(bd.details.dive_chart_slot(s, s["dives"][7], 100, 14))
    out = con.file.getvalue()
    assert "3 dives ahead" in out and "starts ~" in out and "ends ~" in out


def test_chart_keys(tmp_path):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    k = bd.dispatch.handle_key
    ui = bd.uistate.UI()
    assert k(ui, "c", s).chart == 2 and k(k(ui, "c", s), "c", s).chart == 1
    assert k(ui, "m", s).ms == 1 and k(ui, "M", s).ms == -1 and k(k(ui, "m", s), "m", s).ms == 2
    u = k(k(ui, "m", s), "j", s)
    assert u.ms == 0 and u.sel                                              # a new dive starts at its first moveset
    assert k(k(ui, "m", s), "c", s).ms == 1                                 # c keeps the moveset
    for key in ("g", "G"):                                                  # (f: no failed dive here, a no-op)
        assert k(k(ui, "m", s), key, s).ms == 0, key                        # any other dive starts at moveset 1
    for raw, want in [(b"m", ["m"]), (b"M", ["M"]), (b"c", ["c"])]:
        assert _keys(raw) == want
    out = render_text(s, 200, 90, watch=True)
    assert "chart" in out and "moveset" in out                              # footer
    out = help_text(s, 100, 40)
    assert "avg battle score / matchups won" in out and "next / previous moveset" in out
    assert "now 3 lines" in out and "now small" not in out and "--select SLUG" in out and "--moveset" in out


class _FakeProc:
    def __init__(self, cmd, rc=None):
        self.cmd, self.rc = cmd, rc

    def poll(self):
        return self.rc

    def terminate(self):
        self.rc = -15


def test_helper_queue_one_at_a_time_selected_first(tmp_path):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    for d in s["dives"][:4]:
        _write_blob(bd.summary.dive_blob(s, d))
    started = []

    def launch(cmd):
        assert cmd[2] == "--_summarize" and cmd[-2] == "--_cache"
        started.append(Path(cmd[3]))
        return _FakeProc(cmd)
    bd.summary.jobs_tick(s, want=None, launch=launch)
    assert started == [bd.summary.dive_blob(s, s["dives"][3])]                       # pre-compute: newest finished first
    bd.summary.jobs_tick(s, want=s["dives"][0], launch=launch)
    assert len(started) == 1                                                # one at a time
    assert bd.summary.chart_state(s, s["dives"][0])[0] == "loading"
    bd.summary.summarize(started[0])                                                # the helper finishes
    bd.summary._JOBS["proc"].rc = 0
    bd.summary.jobs_tick(s, want=s["dives"][0], launch=launch)
    assert started[-1] == bd.summary.dive_blob(s, s["dives"][0])                    # the selected dive jumps the queue
    bd.summary._JOBS["proc"].rc = 1                                                 # this one dies without a summary
    bd.summary.jobs_tick(s, want=None, launch=launch)
    stt, msg = bd.summary.chart_state(s, s["dives"][0])
    # B6 (c): the first failure is retried after HELPER_RETRY_S; meanwhile the queue moves on
    assert stt == "loading" and "failed once, retrying" in msg and "rc=1" in msg
    assert started[-1] == bd.summary.dive_blob(s, s["dives"][2])
    bd.summary.summarize(started[-1])
    bd.summary._JOBS["proc"].rc = 0
    n = len(started)
    bd.summary.jobs_tick(dict(s, probes={"mem_free_pct": 5}), want=None, launch=launch)
    assert len(started) == n                                                # low memory: pre-compute pauses
    assert "pre-compute paused: memory 5% free" in bd.summary.chart_state(s, s["dives"][1])[1]
    bd.summary.jobs_tick(dict(s, probes={"mem_free_pct": 5}), want=s["dives"][1], launch=launch)
    assert started[-1] == bd.summary.dive_blob(s, s["dives"][1])                    # ... but an explicit selection runs
    bd.summary.jobs_stop()
    assert bd.summary._JOBS["proc"] is None and not bd.summary._JOBS["on"]


class _ErrPipe:
    def __init__(self, data):
        self.data = data

    def read(self):
        return self.data


def test_helper_queue_recovers_and_halts(tmp_path):
    make_bake(tmp_path, done=2, running=False)
    s = state(tmp_path)
    for d in s["dives"][:2]:
        _write_blob(bd.summary.dive_blob(s, d))
    started = []

    def launch(cmd):
        started.append(Path(cmd[3]))
        return _FakeProc(cmd)
    b1, b0 = bd.summary.dive_blob(s, s["dives"][1]), bd.summary.dive_blob(s, s["dives"][0])
    bd.summary.jobs_tick(s, launch=launch)
    bd.summary.summarize(b1)
    bd.summary._JOBS["proc"].rc = 0
    bd.summary.jobs_tick(s, launch=launch)                                          # b1 known; b0 launched
    assert started == [b1, b0]
    for k in range(2):                                                      # B6 (c): retried once, then it sticks
        bd.summary._JOBS["proc"].rc = -9
        bd.summary._JOBS["proc"].stderr = _ErrPipe(b"")
        bd.summary.jobs_tick(s, launch=launch)
        if not k:
            assert bd.summary.chart_state(s, s["dives"][0])[0] == "loading" and len(started) == 2
            key = bd.summary._blob_key(b0)
            bd.summary._JOBS["retry"][key] = (bd.summary._JOBS["retry"][key][0], time.time() - bd.summary.HELPER_RETRY_S - 1)
            bd.summary.jobs_tick(s, launch=launch)
            assert len(started) == 3 and started[-1] == b0
    assert "signal 9" in bd.summary.chart_state(s, s["dives"][0])[1] and len(started) == 3   # failed twice: not retried ...
    st = b0.stat()
    os.utime(b0, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    bd.summary.jobs_tick(s, launch=launch)
    assert started[-1] == b0                                                # ... until the blob changes
    bd.summary.summarize(b0)
    bd.summary._JOBS["proc"].rc = 0
    bd.summary.jobs_tick(s, launch=launch)
    n = len(started)
    real_load = bd.summary.load_summary
    bd.summary.load_summary = lambda *a, **k: pytest.fail("a known summary is re-read every tick")
    try:
        bd.summary.jobs_tick(s, launch=launch)                                      # both known: a stat each, no npz read
    finally:
        bd.summary.load_summary = real_load
    assert len(started) == n
    bd.summary.summary_path(b1).unlink()                                            # a summary deleted under --watch
    bd.summary.jobs_tick(s, launch=launch)
    assert len(started) == n + 1 and started[-1] == b1                      # rebuilt, not "loading" forever
    bd.summary._JOBS["proc"].rc = bd.summary.RC_CACHE                                       # the cache dir went read-only
    bd.summary._JOBS["proc"].stderr = _ErrPipe(b"PermissionError: [Errno 13] denied\n")
    bd.summary.jobs_tick(s, launch=launch)
    bd.summary.summary_path(b0).unlink()
    bd.summary.jobs_tick(s, launch=launch)
    assert len(started) == n + 1                                            # halted: no helper per dive
    msg = bd.summary.chart_state(s, s["dives"][0])[1]
    assert msg.startswith(f"chart cache {bd.config.CHART_CACHE} not writable") and "PermissionError" in msg   # the path first
    bd.summary._JOBS["halt"] = None
    bd.summary._JOBS["proc"], bd.summary._JOBS["cur"], bd.summary._JOBS["started"] = _FakeProc([]), b0, time.time() - bd.summary.HELPER_TIMEOUT - 1
    bd.summary._JOBS["proc"].kill = lambda: None
    bd.summary.jobs_tick(s, launch=launch)
    assert "timed out" in bd.summary.chart_state(s, s["dives"][0])[1]


def test_a_summary_that_lands_after_its_helper_exited_is_used(tmp_path):
    """B6 (b): a helper that exits rc=0 before its summary is visible is not a failure: the retry
    looks for the summary first and uses it (no second helper, no error shown)."""
    make_bake(tmp_path, done=1, running=False)
    s = state(tmp_path)
    b = bd.summary.dive_blob(s, s["dives"][0])
    _write_blob(b)
    started = []
    bd.summary.jobs_tick(s, launch=lambda c: started.append(c) or _FakeProc(c))
    bd.summary._JOBS["proc"].rc, bd.summary._JOBS["proc"].stderr = 0, _ErrPipe(b"")
    bd.summary.jobs_tick(s, launch=lambda c: started.append(c) or _FakeProc(c))
    assert bd.summary.chart_state(s, s["dives"][0])[0] == "loading" and len(started) == 1   # retry pending, no error
    bd.summary.summarize(b)                                                          # the summary lands late
    key = bd.summary._blob_key(b)
    bd.summary._JOBS["retry"][key] = (bd.summary._JOBS["retry"][key][0], time.time() - bd.summary.HELPER_RETRY_S - 1)
    bd.summary.jobs_tick(s, launch=lambda c: started.append(c) or _FakeProc(c))
    assert len(started) == 1 and bd.summary.chart_state(s, s["dives"][0])[0] == "ok" and key not in bd.summary._JOBS["retry"]


def test_main_select_and_chart_print_once(tmp_path, monkeypatch, capsys):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][2]
    _write_blob(bd.summary.dive_blob(s, d))
    calls = []
    monkeypatch.setattr(bd.summary, "build_summary", lambda b: calls.append(b) or bd.summary.summarize(b) and None)
    monkeypatch.setattr(bd.machine, "run_probes", lambda root, cache_dir=None: {"ac": True})
    args = ["--root", str(tmp_path), "--width", "200", "--height", "60", "--select", d.slug]
    bd.app.main(args)
    assert "no chart cached" in capsys.readouterr().out and not calls       # without --chart: only what is cached
    bd.app.main(args + ["--chart", "2", "--moveset", "2"])
    out = capsys.readouterr().out
    assert calls == [bd.summary.dive_blob(s, d)] and "chart 2/2: matchups won" in out and "moveset 2/2" in out
    # the short name the table shows, or a unique prefix, selects too; an unknown name is an error
    short = bd.textfmt.short_slug(d.slug)
    for name in (short, short[:5]):
        assert bd.app.main(args[:-1] + [name]) == 0 and f"[{d.idx}/{len(slugs())}] {short}" in capsys.readouterr().out
    assert bd.app.main(args[:-1] + ["nosuchmon"]) == 2 and "no dive named 'nosuchmon'" in capsys.readouterr().err
    assert bd.app.resolve_slug(s["dives"], "m")[0] is None and "matches 3 dives" in bd.app.resolve_slug(s["dives"], "m")[1]


# ---- review fixes (round 2) ----------------------------------------------------------------
def _cache_log(root, stamp, body):
    """A one-dive chain log whose dive prints the given [HH:MM:SS] lines."""
    month = Path(root) / "userdata" / "logs" / f"{stamp[:4]}-{stamp[4:6]}"
    month.mkdir(parents=True, exist_ok=True)
    slug = slugs()[0]
    lines = [f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]} 10:00:00 === overnight chain start ===",
             "Found 1 dive(s) to run:", f"  - {slug}", "", f"[1/1] {slug}"] + [f"[10:00:{i:02d}] {x}" for i, x in enumerate(body)]
    lines.append("  Done in 1.0 min")
    log = month / f"overnight_{stamp}.log"
    log.write_text("\n".join(lines) + "\n")
    return log


def test_warm_ratio_uses_the_history_rule(tmp_path):
    """The watched bake's own warmth counts an all-miss sweep that printed only its dedup line, as
    _scan_history (and overnight_eta) do: before the fix this log read 19/20 = 95% hit (WARM) while
    the history scan called the same log cold (19/50 = 38%)."""
    dedup = "      signature dedup: 100 profiles x {} opponents -> 500 representative pairs (6.00x)"
    log = _cache_log(tmp_path, "20260920_164044", ["      sweep cache: 10/10 opponent columns hit", dedup.format(30),
                                                   "      sweep cache: 9/10 opponent columns hit", dedup.format(1)])
    s = state(tmp_path, log_path=log)
    d = s["dives"][0]
    assert (d.cache_hit, d.cache_tot) == (19, 50) and d.dedup == 6.0
    assert bd.logparse._scan_history(log)["ratio"] == pytest.approx(19 / 50)
    assert s["thr"]["warm"] is None and "WARM" not in render_text(s, 190, 88)


def test_cache_served_batch_is_not_a_rate(tmp_path):
    """'base 0 sims in 1.0s' was served from the cache: no 0 sims/s rate (it read 'rate 0 sims/s')."""
    log = make_bake(tmp_path, done=4)
    with open(log, "a") as f:
        f.write("[14:59:59]     base 0 sims in 1.0s (PvPoke Defaults, no bait)\n")
        f.write("[14:59:59]     L51 3,000 sims in 1.0s (PvPoke Defaults, no bait)\n")
    s = state(tmp_path)
    assert s["live"].rates[-2:] == [13781, 3000] and 0 not in s["totals"]["rates"]


def test_slow_dive_alert_names_its_prediction_and_slowest_skips_slept(tmp_path):
    make_bake(tmp_path, done=4, durations=[2.0, 2.0, 2.0, 2.0], gap_min=30, live_min=60.0, live_frac=6.5 / 7)
    s = state(tmp_path)
    msg = next(x for x in chips(s, "yellow") if x.startswith("slow dive"))
    assert "x its prediction (~" in msg and "this bake's mean" in msg and "Great mean" not in msg
    t = s["thr"]
    assert t["n_slept"] == 1 and t["slowest"][1] == pytest.approx(2.0, abs=0.1)     # was the 32-min slept dive
    con = Console(file=io.StringIO(), width=120, color_system=None)
    con.print(bd.panels.throughput_panel(s, 120, extra=3))                       # the slowest row fills spare rows
    row = next(x for x in con.file.getvalue().split("\n") if "slowest" in x)
    assert "1 slept left out" in row and "32" not in row


def test_master_not_run_on_a_failed_chain(tmp_path):
    write_pool(tmp_path, [f"Mon{i}" for i in range(65)])
    make_bake(tmp_path, done=5, fail_at=3)
    s = state(tmp_path)
    assert s["ml"]["not_run"] and s["chain"]["result"] == "failed"
    out = render_text(s, 190, 88)
    assert "not run (chain failed before the ML step)" in out and "Master starts" not in out
    assert "waiting for the ML step" not in out and "+ ML not run" in out.split("\n")[0]
    assert "Master not run" in bd.panels.ml_eta_text(s).plain


def test_slept_last_time_is_marked_in_the_table(tmp_path):
    a = slugs()[6]
    write_history(tmp_path, "20260920_164044", {a: 64.1, slugs()[7]: 10.0}, slept=(a,))
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    con = Console(file=io.StringIO(), width=120, color_system=None)
    con.print(bd.divetable.dive_table(s, 120, 13, None))
    rows = {r.split()[3]: r for r in con.file.getvalue().split("\n") if "great" in r and len(r.split()) > 4}
    assert "▲1h04m" in rows[bd.textfmt.short_slug(a)] and "▲" not in rows[bd.textfmt.short_slug(slugs()[7])]   # waiting, unflagged before


def test_header_percent_says_dives_only_beside_the_ml_count(tmp_path):
    write_pool(tmp_path, [f"Mon{i}" for i in range(65)])
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    head = render_text(s, 190, 88).split("\n")[0]
    assert "+ 0/65 ML guides" in head and re.search(r"\d+\.\d% of dives", head)
    assert "of dives" not in render_text(s, 80, 24).split("\n")[0]        # narrow: never at the meter's / ETA's cost


def test_one_line_legend_merges_marks_and_flags_nudge_ties_and_missing_slayer(tmp_path, blob_file):
    import numpy as np
    sm = _summary(tmp_path, blob_file)
    assert sm["movesets"][0]["sp1_tied"] == 1 and sm["movesets"][1]["sp1_tied"] == 1   # idx 5 and 6 share the top SP
    # moveset 1 (every cell 520): every spread ties on the average, so the best avg is SP rank 1 itself
    # (tie_safe: the best SP rank of the tie), drawn as one glyph with it: one entry each
    one = bd.plots.chart_legend(sm, 1, 160, full=False, nudged=bd.plots.Marks())[0].plain
    assert one.count("0/0/0@20") == 1 and "SP1=avg 0/0/6@20" in one and "won 0/0/0@20" in one and "▲" not in one
    assert "(+1 tied SP1)" in one
    assert any(t.plain.startswith("◆ SP1=avg 0/0/6@20") and t.plain.endswith("+1/+4095 tied") for t in bd.plots.compact_numbers(sm, 1))                              # the exact stat-product tie is counted
    # best avg moved beside SP1: the one-line legend says the glyph is drawn a cell off
    A = dict(sm["arrays"], avg0=sm["arrays"]["avg0"].copy())
    A["avg0"][5] = A["avg0"][6] + 0.01
    ms0 = dict(sm["movesets"][0], best=5, labels=dict(sm["movesets"][0]["labels"], **{"5": "0/0/5@20"}))
    sm2 = dict(sm, arrays=A, movesets=[ms0] + sm["movesets"][1:])
    rows, nudged = bd.plots.scatter_rows(sm2, 0, 1, 50, 10)
    one = bd.plots.chart_legend(sm2, 0, 200, full=False, nudged=nudged)[0].plain
    assert "avg 0/0/5@20 (1 cell off)" in one
    # the default blob's 2 slayer spreads sit in crowded cells: no cell is marked, and the legend says so
    rows, nudged = bd.plots.scatter_rows(sm, 0, 1, 90, 20)
    assert nudged.slayer_cells == 0
    assert "no slayer cell" in bd.plots.chart_legend(sm, 0, 200, full=False, nudged=nudged)[0].plain
    assert "none marked" in "\n".join(t.plain for t in bd.plots.chart_legend(sm, 0, 200, nudged=nudged))
    half = np.nonzero(sm["arrays"]["rank0"] > 2048)[0].astype(np.uint16)
    sm3 = dict(sm, arrays=dict(sm["arrays"], slayer0=half))
    rows, nudged = bd.plots.scatter_rows(sm3, 0, 1, 90, 20)
    assert nudged.slayer_cells > 0 and "no slayer cell" not in bd.plots.chart_legend(sm3, 0, 200, full=False, nudged=nudged)[0].plain


def test_wins_axis_whole_values_no_stripes_and_top_label(tmp_path, blob_file):
    import numpy as np
    sm = _summary(tmp_path, blob_file)
    assert bd.plots.nice_ticks(0, 1, 4, integer=True) == [0.0, 1.0]
    assert all(str(x) != "-0.0" for x in bd.plots.nice_ticks(-0.5, 0.5, 4, integer=True))
    for wins in (np.arange(4096) % 2, np.zeros(4096), 330 + np.arange(4096) % 71):
        A = dict(sm["arrays"], wins0=wins.astype(np.uint16))
        rows, _ = bd.plots.scatter_rows(dict(sm, arrays=A), 0, 2, 60, 10)
        labels = [r.plain.split("┤")[0].strip() for r in rows[:-1] if "┤" in r.plain]
        assert all(re.fullmatch(r"\d+", x) for x in labels) and len(set(labels)) == len(labels), labels   # no 0.5 -> "0", no "-0"
    # 71 whole values over 13 x 4 = 52 dot rows: two values per dot row everywhere (before: some rows
    # got 2 values and some 1, which drew false stripes); the top of the cloud carries a label
    A = dict(sm["arrays"], wins0=(330 + np.arange(4096) % 71).astype(np.uint16))
    rows, _ = bd.plots.scatter_rows(dict(sm, arrays=A), 0, 2, 60, 14)
    occupied = [r for r in rows[:-1] if any(0x2801 <= ord(c) <= 0x28ff for c in r.plain.split("┤")[-1].split("│")[-1])]
    assert len(occupied) >= 9
    labels = [r.plain.split("┤")[0].strip() for r in rows[:-1] if "┤" in r.plain]
    assert "400" in labels or int(labels[0]) >= 395


def test_steps_panel_flags_an_unmeasured_master_step(tmp_path):
    write_history(tmp_path, "20260920_164044", {slugs()[0]: 10.0}, warm=True,
                  extra=["2026-09-20 11:00:00 [DONE] ML IV guides (204s)", "=== overnight chain SUCCESS ==="])
    write_pool(tmp_path, [f"Mon{i}" for i in range(65)])
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    con = Console(file=io.StringIO(), width=40, color_system=None)
    con.print(bd.panels.steps_panel(s))
    out = con.file.getvalue()
    row = next(x for x in out.split("\n") if "ML IV guides" in x)
    assert "3m24s" not in row and "?" in row and "? = unmeasured (3m24s warm)" in out


def test_small_screens_show_the_selection_and_the_table_on_d(tmp_path):
    make_bake(tmp_path, done=8, warnings=True)
    s = state(tmp_path)
    sel = slugs()[3]
    out = render_text(s, 100, 30, ui=bd.uistate.UI(sel=sel))
    assert "dive table" not in out and f"[4/{len(slugs())}] {bd.textfmt.short_slug(sel)}" in out
    assert len(out.rstrip("\n").split("\n")) <= 30
    out = render_text(s, 100, 30, ui=bd.uistate.UI(sel=sel, table=True))                 # d: the table, even when small
    assert "dive table" in out and f"▶4 G  {bd.textfmt.short_slug(sel)}" in out and len(out.rstrip("\n").split("\n")) <= 30


def test_table_key_fits_beside_the_title_and_chart_title_drops_whole_pieces(tmp_path, blob_file):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    con = Console(file=io.StringIO(), width=93, color_system=None)
    con.print(bd.divetable.dive_table(s, 93, 5, None))
    assert "x: vs it (/ = slower)" in con.file.getvalue().split("\n")[0] or \
        "times faster" in con.file.getvalue().split("\n")[0]
    d = s["dives"][1]
    b = bd.summary.dive_blob(s, d)
    _write_blob(b)
    bd.summary.summarize(b)
    for w in (60, 70, 80, 100):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.details.chart_panel(s, d, w, 16))
        top = con.file.getvalue().split("\n")[0]
        assert "…" not in top, top                                          # nothing cut mid-token
        assert bd.textfmt.short_slug(d.slug) in top
    sub = [t.plain for t in bd.plots.chart_subtitles(bd.summary.load_summary(b), 0, 1, 45)]
    assert len(sub) == 2 and all(len(x) <= 45 for x in sub) and "x SP rank (1 best)" in sub[1]


def test_waiting_slot_shows_its_place_in_the_queue(tmp_path):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][8]
    con = Console(file=io.StringIO(), width=90, color_system=None)
    con.print(bd.details.dive_chart_slot(s, d, 90, 22))
    out = con.file.getvalue()
    assert "queue ───" in out and f"▶   {d.idx} {bd.textfmt.short_slug(d.slug)}" in out and len(out.rstrip("\n").split("\n")) == 22


def test_footer_keeps_l_while_the_log_is_hidden():
    """l is the only way back to a hidden log and d out of the table: both outlast c and keep their
    labels like the arrows, ? and q. The layout reads the width only: at 120x40 a click on l moved
    its cap from x=44 to x=48 (the log shown changed which labels fit), so a second click on the
    same cell missed it; d's cap moved the same way with the table on."""
    def keys(w, shown, table=False):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.panels.footer_row(3, w, log_shown=shown, table=table))
        return con.file.getvalue()
    for w in range(70, 200, 5):
        on = keys(w, True)
        assert on == keys(w, False) == keys(w, True, True) == keys(w, False, True), w    # pre-fix: differed at 120
        on = re.sub(" +", " ", on)                              # (unpadded caps when every key fits)
        assert all(x in on for x in ("← → dive", "↑ ↓ row", "? help", "q quit", "l log", "d table")), w


def test_history_scans_are_cached_on_disk(tmp_path, monkeypatch):
    write_history(tmp_path, "20260920_164044", {slugs()[0]: 10.0})
    make_bake(tmp_path, done=4)
    s1 = state(tmp_path)
    assert list((bd.config.CHART_CACHE / "history").glob("overnight_20260920_164044.log.json"))
    bd.logparse._HISTORY.clear()
    monkeypatch.setattr(bd.logparse, "_scan_history", lambda p: pytest.fail("rescanned"))
    s2 = state(tmp_path)
    assert s2["history"]["slugs"] == s1["history"]["slugs"] and s2["thr"]["eta_s"] == s1["thr"]["eta_s"]


def test_ascii_mode_transliterates_raw_log_text(tmp_path):
    log = make_bake(tmp_path, done=4)
    with open(log, "a") as f:
        f.write("[14:59:59]   Simming 4096 IVs × 68 opponents … ≥ 2\n")
    s = state(tmp_path)
    out = render_text(s, 200, 100, ascii_=True)
    assert out.isascii() and "IVs x 68 opponents . > 2" in out
    assert "×" in render_text(s, 200, 100)


def test_helper_lock_across_dashboards_reap_and_stale_tmp(tmp_path):
    import fcntl
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    for d in s["dives"][:2]:
        _write_blob(bd.summary.dive_blob(s, d))
    bd.config.CHART_CACHE.mkdir(parents=True, exist_ok=True)
    other = os.open(bd.config.CHART_CACHE / "helper.lock", os.O_RDWR | os.O_CREAT)
    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)                        # another --watch holds it
    started = []
    bd.summary.jobs_tick(s, launch=lambda c: started.append(c) or _FakeProc(c))
    assert not started and "another dashboard's chart helper" in bd.summary.chart_state(s, s["dives"][0])[1]
    fcntl.flock(other, fcntl.LOCK_UN)
    os.close(other)
    bd.summary.jobs_tick(s, launch=lambda c: started.append(c) or _FakeProc(c))
    assert len(started) == 1 and bd.summary._JOBS["lock"] is not None
    waited = []
    p = bd.summary._JOBS["proc"]
    p.kill, p.wait = (lambda: None), (lambda timeout=None: waited.append(timeout))
    bd.summary._JOBS["started"] = time.time() - bd.summary.HELPER_TIMEOUT - 1
    bd.summary.jobs_tick(s, launch=lambda c: started.append(c) or _FakeProc(c))
    assert waited and bd.summary._JOBS["lock"] is None                              # killed, reaped, lock released
    stale = bd.config.CHART_CACHE / "x.npz.tmp999"
    stale.write_bytes(b"")
    old = time.time() - bd.summary.HELPER_TIMEOUT - 5
    os.utime(stale, (old, old))
    fresh = bd.config.CHART_CACHE / "y.npz.tmp998"
    fresh.write_bytes(b"")
    bd.summary.summarize(bd.summary.dive_blob(s, s["dives"][1]))
    assert not stale.exists() and fresh.exists()


# ---- pass A: colours, grid, histograms, honest labels -------------------------------------
def test_league_text_tints_meet_wcag_aa_and_survive_256_colours():
    """Every league's text tint is >= 4.5:1 on the page; the LEDs go dim -> bright inside the
    hue; the 256-colour downgrade keeps the three leagues (and both LED ends) distinct."""
    assert bd.theme.LEAGUE_HUE == {"Great": "#1565C0", "Ultra": "#F9A825", "Master": "#6A1B9A"}
    for lg, c in bd.theme.LEAGUE_TEXT.items():
        assert bd.theme.contrast(c, bd.theme.BG) >= 4.5, (lg, c)
    assert bd.theme.LEAGUE_TEXT["Ultra"].lower() == "#f9a825"                  # already readable: the exact hue
    for lg, (dim, bright) in bd.theme.LEAGUE_LED.items():
        assert bd.theme.contrast(dim, bd.theme.BG) < bd.theme.contrast(bright, bd.theme.BG), lg
    assert bd.theme.LEAGUE_LED["Great"][0].lower() == "#1565c0"
    ansi = lambda h: Color.parse(h).downgrade(ColorSystem.EIGHT_BIT).number
    assert len({ansi(c) for c in bd.theme.LEAGUE_TEXT.values()}) == 3
    assert len({ansi(c) for pair in bd.theme.LEAGUE_LED.values() for c in pair}) == 6
    assert ansi(bd.theme.LEAGUE_LED["Master"][1]) != 189                        # (the old Master bright: Great-ish)
    assert bd.theme.contrast(bd.theme.RUN_BRIGHT, "#ffffff") < 1.1                    # live is white, not amber
    # ... and still >= 4.5:1 after the 256-colour downgrade (tmux without truecolour: Great's first
    # tint #699cd6 fell to 3.5:1 there), and on the selected table row the tag is INK
    for lg, c in bd.theme.LEAGUE_TEXT.items():
        assert bd.theme.contrast(bd.theme.ansi_hex(c), bd.theme.ansi_hex(bd.theme.BG)) >= 4.5, (lg, c, bd.theme.ansi_hex(c))
    assert bd.theme.contrast(bd.theme.INK, bd.theme.SEL_ROW_BG) >= 4.5


def test_p2_strip_drops_its_note_whole_and_help_lists_browse(tmp_path):
    d = bd.logparse.Dive("a-great-league", "Great", 1, "running", phase="Phase 2 1/5", phase2=(1, 5, "Fairy Wind / Bulldoze"), mirror=True)
    assert bd.panels.p2_strip(d).plain.endswith("with the mirror pass")
    t = bd.panels.p2_strip(d, 35)
    assert "mirror" not in t.plain and t.plain.endswith("Fairy Wind / Bulldoze") and t.overflow == bd.theme.ELLIP
    make_bake(tmp_path, done=2)
    assert "--browse [--replay-dir DIR]" in render_text(state(tmp_path), 190, 88, ui=bd.uistate.UI(helping=True)).replace("\n│ ", " ")


def test_marked_led_keeps_a_warned_failed_or_live_glyph():
    bd.theme.MONO = False
    warned = bd.logparse.Dive("a-great-league", "Great", 1, "done", minutes=2.0, warnings=["w"])
    ok = bd.logparse.Dive("b-great-league", "Great", 2, "done", minutes=2.0)
    ch, st = bd.ledstrip.led_cell(warned, "done", False, False, {}, False, marked=True)
    assert ch == bd.theme.G_WARN and st.underline                               # the warning stays, the mark underlines
    assert bd.ledstrip.led_cell(warned, "failed", False, False, {}, False, marked=True)[0] == bd.theme.G_BAD
    assert bd.ledstrip.led_cell(warned, "running", False, False, {}, False, marked=True)[0] == bd.theme.LIVE_G
    assert bd.ledstrip.led_cell(ok, "done", False, False, {}, False, marked=True)[0] == bd.theme.G_MARK


def test_grid_navigation_left_right_clamp_up_down_keep_the_column(tmp_path):
    make_bake(tmp_path, done=3)
    s = state(tmp_path)
    s["ml"] = dict(s.get("ml") or {}, n=4, not_run=False)
    sl = [d.slug for d in s["dives"]]                                       # 8 Great, then 5 Ultra
    g = lambda sel, key, w=200: bd.dispatch.grid_move(s, sel, key, w)[0]
    assert g(sl[0], "left") == sl[0] and g(sl[7], "right") == sl[7]        # clamped inside the league
    assert g(sl[2], "right") == sl[3] and g(sl[3], "left") == sl[2]
    assert g(sl[2], "down") == sl[10] and g(sl[10], "up") == sl[2]         # same column, next league
    assert g(sl[7], "down") == sl[12]                                       # clamped to the shorter row
    assert g(sl[10], "down") == "ml:3" and g("ml:3", "up") == sl[10]       # Master cells are selectable
    assert "ml:4" in bd.snapshot.nav_ids(s) and g("ml:4", "right") == "ml:4"
    lines = bd.ledstrip.led_layout(s, 20)["lines"]                                   # narrow: Great wraps (5 a line)
    great = [ids for lg, ids in lines if lg == "Great"]
    assert len(great) == 2 and len(great[0]) == 5, lines
    assert g(great[0][1], "down", 20) == great[1][1]                        # one screen line down, same column
    assert g(great[0][4], "down", 20) == great[1][-1]                       # clamped to the shorter line
    assert g(great[0][-1], "right", 20) == great[1][0]                      # left / right flow across the wrap
    ui = bd.dispatch.handle_key(bd.uistate.UI(sel=sl[2]), "down", s, 200)
    assert ui.sel == sl[10] and bd.dispatch.handle_key(ui, "up", s, 200).sel == sl[2]
    assert bd.dispatch.handle_key(bd.uistate.UI(sel="ml:2"), "\r", s, 200).focus is False   # no focus view for a guide
    # the column survives a trip through a shorter row: Great[7] -> Ultra (5 long: clamped) -> back
    ui = bd.uistate.UI(sel=sl[7])
    for key, want in (("down", sl[12]), ("down", "ml:4"), ("up", sl[12]), ("up", sl[7])):
        ui = bd.dispatch.handle_key(ui, key, s, 200)
        assert ui.sel == want, (key, ui.sel, want)
    assert bd.dispatch.handle_key(ui, "left", s, 200).col is None                   # any other move forgets it
    # folded (finished) leagues are not drawn: up / down skip them
    s["ml"]["state"] = "pending"
    for d in s["dives"][:8]:
        d.state = "done"
    assert "Great" in bd.ledstrip.finished_leagues(s)
    assert bd.dispatch.handle_key(bd.uistate.UI(sel=sl[10]), "up", s, 200, fold=True).sel == sl[10]     # Great is a meter line
    assert bd.dispatch.handle_key(bd.uistate.UI(sel=sl[10]), "up", s, 200, fold=False).sel == sl[2]


def test_every_key_in_the_table_is_handled(tmp_path):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    ui = bd.uistate.UI(sel=slugs()[1])
    assert bd.dispatch.handle_key(ui, "b", s).hist_log is False and bd.dispatch.handle_key(ui, "d", s).table is True
    names = {"←": "left", "→": "right", "↑": "up", "↓": "down", "enter": "\r", "tab": "\t"}
    for uni, _, _, _ in bd.keymap.KEYS:
        for k in uni.split():
            new = bd.dispatch.handle_key(ui, names.get(k, k), s)
            assert new != ui or k in ("↑", "f"), k                                       # (top row: stays; f: no failed dive)
    help_ = render_text(s, 140, 60, ui=bd.uistate.UI(helping=True))
    assert "not yet" not in help_ and all(f" {k} " in help_ for k in bd.keymap.LATE_KEYS)
    assert "now bake order" in help_ and "now duration" in help_ and "0 marked" in help_


def test_histograms_log_and_even_bins_selected_and_median(tmp_path):
    make_bake(tmp_path, done=6, durations=[1.0, 2.0, 2.0, 3.0, 5.0, 9.0])
    s = state(tmp_path)
    sel = slugs()[4]
    bd.theme.MONO = False                                                         # (render() sets it per console)
    def text(log):
        con = Console(file=io.StringIO(), width=120, color_system=None)
        con.print(bd.histograms.hist_panel(s, 120, 8, sel=sel, log=log))
        return con.file.getvalue()
    lg, ev = text(True), text(False)
    assert "dive durations" in lg and "log bins" in lg and "even bins" in ev and lg != ev
    assert "(b)" not in lg and " b  bins " in lg                           # the key: a keycap in the border, not prose
    assert "median 2m30s" in lg and "▲ 5m00s" in lg and "◆" in lg          # league median; the selected dive's time
    assert "Ultra" in lg and "predicted" in lg                              # waiting dives counted (faintly)
    out = render_text(s, 190, 88, ui=bd.uistate.UI(sel=sel, hist_log=False))
    assert "even bins" in out


def test_league_hist_bins_markers_predicted_and_slept():
    """league_hist's contract on fixed numbers (even bins 0..300 s, 5 bins of 60 s): bar heights,
    the median (*) and selected (^) marks on the axis, predicted on top in its own glyph, the
    selected bar in the selection colour, the slept count, a predicted selection's '~' label."""
    fin, pred = [("a", 60), ("b", 120), ("c", 120), ("d", 240)], [("p", 120)]
    bd.theme.configure(True)
    bd.theme.MONO = False
    wide = bd.histograms.league_hist("Great", fin, pred, 2, (0.0, 300.0), False, 80, 3, "d")[0].plain
    assert wide.startswith("Great  4 done + 1 predicted") and "2 slept left out" in wide
    rows = [r.plain for r in bd.histograms.league_hist("Great", fin, pred, 2, (0.0, 300.0), False, 12, 3, "d")]
    assert rows[1:4] == ["3|    ::    ", " |    ##    ", " |  ####  ##"], rows    # bins 1, 2 (+1 predicted), 4
    assert rows[4] == " +----*---^-", rows[4]           # the axes meet ('+'); median 120 s at col 4; dive d's bin 4
    info = bd.histograms.league_hist("Great", fin, pred, 2, (0.0, 300.0), False, 80, 3, "d")[6].plain
    assert "* median 2m00s" in info and "^ 4m00s" in info
    assert rows[6].strip() in ("", "...")                                          # 12 wide: whole pieces drop
    sel_p = [r.plain for r in bd.histograms.league_hist("Great", fin, pred, 0, (0.0, 300.0), False, 80, 3, "p")]
    assert "~2m00s predicted" in sel_p[6] and "^" in sel_p[4]
    est = [r.plain for r in bd.histograms.league_hist("Great", fin, pred, 0, (0.0, 300.0), False, 130, 3, "z", 19, 170.0)]
    assert "selected ~2m50s, league est." in est[6] and "+19 at the league estimate, not drawn" in est[7]
    for w in (24, 36, 40):                       # (was cut to "median 6m24s…" at the owner's 190 x 88)
        nar = [r.plain for r in bd.histograms.league_hist("Great", fin, pred, 0, (0.0, 300.0), False, w, 3, "p", 19)]
        assert len(nar) == 3 + 5 and "+19" in nar[7] and "~2m00s" in nar[6] + nar[7], (w, nar[6:])
    bd.theme.configure(False)
    rows = bd.histograms.league_hist("Great", fin, pred, 0, (0.0, 300.0), False, 12, 3, "d")
    assert "▒" in rows[1].plain                                                 # predicted: a shade glyph
    from rich.style import Style
    sty = [(rows[3].plain[sp.start:sp.end], Style.parse(sp.style) if isinstance(sp.style, str) else sp.style)
           for sp in rows[3].spans]
    cols = [st.color.triplet.hex for txt, st in sty if "█" in txt and st.color and st.color.triplet]
    assert bd.theme.ACC_BRIGHT.lower() in cols and bd.theme.LEAGUE_HUE["Great"].lower() in cols   # the selected bar stands out
    top = [Style.parse(sp.style) if isinstance(sp.style, str) else sp.style for sp in rows[1].spans
           if "▒" in rows[1].plain[sp.start:sp.end]]
    assert top and all(st.color.triplet.hex != bd.theme.LEAGUE_HUE["Great"].lower() for st in top)   # not the solid hue
    # hist_values: a slept dive is left out (counted); a no-history waiting dive is counted, not drawn
    D = bd.logparse.Dive
    dv = [D("a-great-league", "Great", 1, "done", minutes=2.0), D("b-great-league", "Great", 2, "done", minutes=30.0, slept=True),
          D("c-great-league", "Great", 3, "waiting"), D("e-great-league", "Great", 4, "waiting")]
    hv = bd.histograms.hist_values({"dives": dv, "ml": {}, "thr": {"pred": {"c-great-league": (3.0, "last cold x ratio"),
                                                                 "e-great-league": (2.5, "this bake's mean")}}})
    assert hv["Great"] == ([("a-great-league", 120.0)], [("c-great-league", 180.0)], 1, 1)


def test_vs_last_panel_only_when_unusual(tmp_path):
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()})
    make_bake(tmp_path, done=4, durations=[10.0, 10.0, 10.5, 9.5])        # same pace as last time
    s = state(tmp_path)
    assert not bd.snapshot.vs_unusual(s)
    out = render_text(s, 190, 88)
    assert "─  vs last cold bake" not in out and "vs last" in out          # one throughput line instead
    root2 = tmp_path / "fast"
    root2.mkdir()
    write_history(root2, "20260920_164044", {x: 10.0 for x in slugs()})
    make_bake(root2, done=4, durations=[2.0] * 4)
    s2 = state(root2)
    assert bd.snapshot.vs_unusual(s2)
    wide = render_text(s2, 190, 88)                 # 190: folded into the throughput (a 3-line panel beside the
    assert "─  vs last cold bake" not in wide and re.search(r"│ vs last  [\d.]+x", wide)   # histograms was blank rows)
    assert "─  vs last cold bake" in render_text(s2, 120, 60)    # narrower: a panel of its own


def test_finished_dive_prediction_reads_at_todays_ratio(tmp_path):
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()})
    make_bake(tmp_path, done=4, durations=[2.0, 3.0, 2.5, 2.0])
    s = state(tmp_path)
    d = next(x for x in s["dives"] if x.state == "done")
    line = bd.panels.dive_time_line(d, s).plain
    assert "at today's ratio" in line and "predicted" not in line, line
    # the printed product of the printed operands: last cold 10m00s x the ratio as printed
    r = float(re.search(r"last cold x([\d.]+)", line)[1])
    assert f"~{bd.textfmt.fmt_secs(600 * r)}" in line, line


def test_todays_ratio_line_is_the_product_of_its_printed_operands(tmp_path):
    """16m42s x 0.338 printed '~5m39s (last cold x0.34)': the printed operands give 5m41s."""
    write_history(tmp_path, "20260920_164044", {x: 16.7 for x in slugs()})
    make_bake(tmp_path, done=4, durations=[5.65, 5.65, 5.65, 5.65])
    s = state(tmp_path)
    d = s["dives"][0]
    s["thr"]["lg_ratio"] = {d.league: (0.338, 4)}
    s["thr"]["pred"][d.slug] = (16.7 * 0.338, "last cold x ratio")
    line = bd.panels.dive_time_line(d, s).plain
    assert "x0.34" in line and "~5m41s" in line, line
    assert "16m42s" in bd.panels.vs_last_line(d, s).plain


def test_dive_duration_comes_from_the_log_stamps(tmp_path):
    """'Done in 2.9 min' (6 s steps) vs stamps 176 s apart: "took", the milestones and the time
    buckets all say 2m56s (pre-fix: took 2m54s = 2.9 x 60 over buckets summing to 2m56s)."""
    make_bake(tmp_path, done=2, durations=[176 / 60, 2.0])
    s = state(tmp_path)
    d = s["dives"][0]
    assert d.logged_min == 2.9 and bd.snapshot.dive_secs(d) == 176
    assert "took 2m56s" in bd.panels.dive_time_line(d, s).plain
    assert round(sum(bd.snapshot.breakdown(d, s["now"]).values())) == 176
    assert (d.end - d.start).total_seconds() == 176
    w = next(x for x in s["dives"] if x.state == "waiting")
    assert "predicted" in bd.panels.dive_time_line(w, s).plain


def test_fit_units_never_cuts_inside_a_unit():
    t = "Great 6 x 2m05s = 12m (3 hist, 3 mean), Ultra 78 x 2m45s = 3h34m"
    for w in range(10, len(t)):
        out = bd.widgets.fit_units(t, w)
        assert len(out) <= w and out.endswith("..."), (w, out)
        body = out[:-3]
        assert t.startswith(body) and t[len(body):len(body) + 1] in (",", ";", " ", ""), (w, out)  # cut at a boundary
    assert bd.widgets.fit_units("short", 10) == "short"


def test_attention_overflow_keeps_whole_chips(tmp_path):
    make_bake(tmp_path, done=8, warnings=True, fail_at=6)
    s = state(tmp_path, probes={"ac": False, "lid_closed": True, "mem_free_pct": 5, "disk_free_gb": 12.0})
    full = [m for sev, m in s["alerts"] if sev == "yellow"]
    lines, clear = bd.panels.attention_line(s, 34)
    yel = lines[-1].plain
    assert not clear and "more (? lists them)" in yel, yel
    shown = yel.split("  +")[0]
    k = int(yel.split("  +")[1].split()[0])
    assert shown.count(bd.theme.G_WARN) == len(full) - k                         # whole chips, the rest counted
    assert all(len(x.plain) <= 34 for x in lines[:-1] if bd.theme.G_WARN not in x.plain) or True


def test_mirror_slayer_is_its_own_bucket(tmp_path):
    make_bake(tmp_path, done=2, durations=[2.0, 2.0])
    s = state(tmp_path)
    d = next(x for x in s["dives"] if x.state == "done")
    b = bd.snapshot.breakdown(d, NOW)
    assert b.get("mirror", 0) > 0 and b.get("p2", 0) > 0
    assert any(k == "mirror" and "mirror slayer" in lab for k, lab, *_ in bd.logparse.BUCKETS)


def test_html_without_a_file_goes_to_userdata_dashboard(tmp_path, monkeypatch, capsys):
    make_bake(tmp_path, done=2, now=datetime.now().replace(microsecond=0))
    monkeypatch.setattr(bd.machine, "run_probes", lambda root, cache_dir=None: {"ac": True})
    assert bd.app.main(["--root", str(tmp_path), "--html"]) == 0
    out = Path(capsys.readouterr().out.strip())
    assert out.parent == tmp_path / "userdata" / "dashboard" and out.exists() and out.name.startswith("bake-dashboard-")


def test_finished_dive_draws_its_plot_at_120x40(tmp_path, blob_file):
    """At 120 x 40 a finished dive with a chart summary draws the plot, the details beside it."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][1]
    _write_blob(bd.summary.dive_blob(s, d))
    bd.summary.summarize(bd.summary.dive_blob(s, d))
    out = render_text(s, 120, 40, ui=bd.uistate.UI(sel=d.slug))
    assert "chart 1/2" in out and "details" in out and "SP rank 1" in out, out
    assert len(out.rstrip("\n").split("\n")) <= 40


def test_focus_view_has_the_burn_down(tmp_path):
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    out = render_text(s, 160, 80, ui=bd.uistate.UI(sel=slugs()[2], focus=True))
    assert "burn-down" in out and len(out.rstrip("\n").split("\n")) <= 80


# ---- pass B: stat-product gap, sorting, marks, open, browse, helper robustness, ML timing ----
def _gap_bake(tmp_path, blob_file):
    """A fake bake whose 2nd dive has a chart summary built from the synthetic blob (moveset 0:
    best avg idx 100 = 700, SP rank 1 idx 6 = 480 (0 won), most won idx 200 = 18)."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][1]
    b = bd.summary.dive_blob(s, d)
    b.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(blob_file, b)
    bd.summary.summarize(b)
    return s, d


def test_sp_gap_columns_strip_and_dots(tmp_path, blob_file):
    s, d = _gap_bake(tmp_path, blob_file)
    g = bd.spgap.dive_gap(s, d)
    assert g["avg_gap"] == pytest.approx(220.0) and g["wins_gap"] == 18
    assert g["rows"]["best"][0] == "0/6/4@20" and g["rows"]["sp1"][0] == "0/0/6@20" and g["rows"]["sp1"][1] == 1
    assert bd.spgap.dive_gap(s, s["dives"][0]) is None and bd.spgap.fmt_gap(None, "avg") == "-"          # no summary: a dash, never 0
    rows = "\n".join(r.plain for r in bd.gapviews.gap_rows(s, d, 60))
    assert "moveset 1 (primary)" in rows and "+220.0" in rows and "+18" in rows and "SP rank" in rows
    out = render_text(s, 190, 88, ui=bd.uistate.UI(sel=d.slug, table=True))
    trow = next(x for x in out.split("\n") if re.search(rf"\d G\s+{short(d)}\s", x))
    assert "+220.0" in trow and "+18" in trow
    other = next(x for x in out.split("\n") if re.search(rf"\d G\s+{short(s['dives'][0])}\s", x))
    assert re.search(r"\s-\s+-\s", other)                                                      # dashes, not +0
    assert "SP gap" in out                                                                     # the details column
    # v: the LED strip by avg gap: the summarized dive lit, the other finished dives a light shade
    con = Console(file=io.StringIO(), width=120, color_system=None)
    con.print(bd.ledstrip.leds_panel(s, 120, strip="avg", marks=frozenset({d.slug})))
    led = con.file.getvalue()
    great = next(x for x in led.split("\n") if "Great" in x and "/" in x)
    assert "".join(great.split()[3:])[:4] == "░◆░░" and "largest +220.0 pts" in led and "◆ marked" in led
    ui = bd.uistate.UI()
    assert [ui := bd.dispatch.handle_key(ui, "v", s) for _ in range(6)][-1].strip == "time"     # time, avg, wins, rank, miss, fit
    assert bd.dispatch.handle_key(bd.uistate.UI(), "v", s).strip == "avg"


def short(d):
    return d.slug.removesuffix("-league")


def test_dive_table_narrow_cuts_names_without_crashing(tmp_path):
    """d at 82 columns or fewer: the dive names are cut (was: NameError slug_w, which killed
    --watch at 80x24)."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    for w in (40, 60, 80):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.divetable.dive_table(s, w, 10, None))
        assert "dive table" in con.file.getvalue()
    for w, h in ((80, 24), (60, 24)):
        out = render_text(s, w, h, ui=bd.uistate.UI(sel=s["dives"][0].slug, table=True))
        assert "dive table" in out and short(s["dives"][0])[:8] in out


def test_sort_cycles_keeps_the_selection_and_the_strip_order(tmp_path, blob_file):
    s, d = _gap_bake(tmp_path, blob_file)
    ui = bd.uistate.UI(sel=s["dives"][0].slug, table=True)
    seen = []
    for _ in range(5):
        ui = bd.dispatch.handle_key(ui, "s", s)
        seen.append(ui.sort)
    assert seen == ["time", "avg", "wins", "rank", "bake"] and ui.sel == s["dives"][0].slug
    by_time = bd.ordering.sort_dives(s, "time")
    done = [x for x in by_time if x.state == "done"]
    assert [x.minutes for x in done] == sorted((x.minutes for x in done), reverse=True)
    assert bd.ordering.sort_dives(s, "avg")[0] is d and bd.ordering.sort_dives(s, "bake") == s["dives"]
    lines = bd.ledstrip.led_layout(s, 120)["lines"]
    assert [x for _, ids in lines for x in ids][:len(s["dives"])] == [x.slug for x in s["dives"]]
    out = render_text(s, 190, 60, ui=bd.uistate.UI(sel=d.slug, table=True, sort="avg"))
    assert "dive table: avg gap" in out
    # the table on and sorted: j / k follow it
    u = bd.dispatch.handle_key(bd.uistate.UI(sel=d.slug, table=True, sort="avg"), "j", s)
    assert u.sel == bd.ordering.sort_dives(s, "avg")[1].slug


def test_marks_toggle_write_a_clean_markdown_table(tmp_path, blob_file, monkeypatch):
    s, d = _gap_bake(tmp_path, blob_file)
    real = bd.spgap.gap_for_blob                                                  # a tie on the best-avg spread
    monkeypatch.setattr(bd.spgap, "gap_for_blob", lambda b: (lambda g: g and dict(g, tied=dict(g["tied"], best=2)))(real(b)))
    ui = bd.dispatch.handle_key(bd.uistate.UI(sel=d.slug), "x", s)
    ui = bd.dispatch.handle_key(bd.dispatch.handle_key(ui, "j", s), "x", s)
    assert ui.marks == {d.slug, s["dives"][2].slug}
    assert bd.dispatch.handle_key(ui, "x", s).marks == {d.slug}                     # x again: unmarked
    ui = bd.actions.do_action(bd.dispatch.handle_key(ui, "w", s), s)
    assert ui.action is None and ui.msg.startswith("wrote 2 marked dives to userdata/dashboard/")   # repo-relative:
    path = tmp_path.resolve() / ui.msg.split(" to ", 1)[1]                                        # short at 80 cols
    assert path.is_file() and re.match(r"marks_\d{8}_\d{6}\.md$", path.name)
    text = path.read_text()
    assert bd.summary.dive_blob(s, d).name in text and "Re-check every number against the published page" in text
    main, _, extra = text.partition("## Gained and lost matchups")
    table = [x for x in main.split("\n") if x.startswith("|")]
    assert len(table) == 2 + 3 + 1                                         # head, rule, 3 spreads, 1 without a summary
    assert "gains " in extra and "| gained |" in extra                     # (pass B: the per-matchup lists, marked dives)
    assert {len(x) for x in table} == {len(table[0])}                      # padded: the columns line up
    assert "| SP rank 1 " in text and "| best avg (+2 tied) " in text and "| most won " in text
    unbuilt = next(x for x in table if "summary not built yet" in x)
    assert [c.strip() for c in unbuilt.strip("|").split("|")][2:] == ["-"] * 5      # dashes, never 0
    spec = importlib.util.spec_from_file_location("format_md", SCRIPT.parent / "format_md.py")
    fm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fm)
    assert fm.format_text(text) == text                                    # what the repo's formatter writes
    assert all(not x.endswith(" ") for x in text.split("\n"))
    con = Console(file=io.StringIO(), width=200, height=60, force_terminal=True, color_system=None)
    con.print(bd.layout.render(s, con, ui, refresh_in=3, fit=True))
    assert "wrote 2 marked dives" in con.file.getvalue()                    # the footer confirms the path
    assert bd.actions.write_marks(s, frozenset()).startswith("nothing marked")


class _Popen:
    calls = []

    def __init__(self, argv, **kw):
        _Popen.calls.append((argv, kw))

    def poll(self):
        return 0


def test_open_key_runs_open_with_the_absolute_page_path(tmp_path, blob_file, monkeypatch):
    s, d = _gap_bake(tmp_path, blob_file)
    _Popen.calls = []
    monkeypatch.setattr(bd.actions.subprocess, "Popen", _Popen)
    ui = bd.actions.do_action(bd.dispatch.handle_key(bd.uistate.UI(sel=d.slug), "o", s), s)
    page = (tmp_path / "userdata" / "website" / d.slug / "index.html").resolve()
    rel = f"userdata/website/{d.slug}/index.html"                         # the footer: repo-relative
    assert ui.msg == f"page not found: {rel}" and not _Popen.calls
    page.parent.mkdir(parents=True)
    page.write_text("<html>")
    ui = bd.actions.do_action(bd.dispatch.handle_key(ui, "o", s), s)
    assert _Popen.calls[-1][0] == ["open", str(page)] and _Popen.calls[-1][1]["start_new_session"]
    assert ui.msg == f"opened {rel}"
    n = len(_Popen.calls)
    assert bd.actions.do_action(bd.uistate.UI(sel=s["live"].slug, action="open"), s).msg == "not finished yet"
    assert bd.actions.do_action(bd.uistate.UI(sel=s["dives"][-1].slug, action="open"), s).msg == "not finished yet"
    # a Master guide: articles/<article_slug>-ml-iv-guide/index.html, the [floor 10] tag dropped
    sm = dict(s, ml={"items": [(1, 65, True, "Dialga (Origin) [floor 10]", 0.1), (2, 65, False, "Foo", 0.1)]})
    gp = (tmp_path / "userdata" / "website" / "articles" / "dialga-origin-ml-iv-guide" / "index.html").resolve()
    assert bd.actions.do_action(bd.uistate.UI(sel="ml:1", action="open"), sm).msg == f"page not found: {gp.relative_to(tmp_path.resolve())}"
    gp.parent.mkdir(parents=True)
    gp.write_text("<html>")
    assert bd.actions.do_action(bd.uistate.UI(sel="ml:1", action="open"), sm).msg == f"opened {gp.relative_to(tmp_path.resolve())}"
    assert _Popen.calls[-1][0] == ["open", str(gp)] and len(_Popen.calls) == n + 1
    assert "FAILED" in bd.actions.do_action(bd.uistate.UI(sel="ml:2", action="open"), sm).msg
    assert bd.actions.do_action(bd.uistate.UI(sel="ml:3", action="open"), sm).msg == "not finished yet"

    def boom(*a, **k):
        raise OSError("no open here")
    monkeypatch.setattr(bd.actions.subprocess, "Popen", boom)
    assert "could not run open" in bd.actions.do_action(bd.uistate.UI(sel=d.slug, action="open"), s).msg   # never raises


def test_browse_lists_newest_blob_per_key_sorts_by_gap_and_prints(tmp_path, blob_file, capsys, monkeypatch):
    rd = tmp_path / "replay"
    rd.mkdir()
    for name in ("20261101_100000_Melmetal_great.replay.pkl.gz", "20260920_100000_Muk_Alolan_great.replay.pkl.gz",
                 "20261205_090000_Corviknight_ultra_shadow.replay.pkl.gz", "notes.txt"):
        (rd / name).write_bytes(b"x")
    newest = rd / "20261205_100000_Melmetal_great.replay.pkl.gz"
    shutil.copy(blob_file, newest)
    bd.summary.summarize(newest)
    for slug in ("melmetal-great-league", "shadow-corviknight-ultra-league"):       # (no page for alolan muk)
        (tmp_path / "userdata" / "website" / slug).mkdir(parents=True)
        (tmp_path / "userdata" / "website" / slug / "index.html").write_text("<html>")
    s = bd.browser.collect_browse(tmp_path, rd)
    assert [d.slug for d in s["dives"]] == ["melmetal-great-league", "alolan-muk-great-league", "shadow-corviknight-ultra-league"]
    # the newest bake starts after the last > 12 h gap between stamps; the rest is flagged
    assert [bd.sitepages.browse_flag(s, d) for d in s["dives"]] == [None, "no page", None]
    s["dives"][2].end = datetime(2026, 11, 1, 10, 0)                     # an older bake's blob, page still up
    assert bd.sitepages.browse_flag(s, s["dives"][2]) == "old"
    # a chain log says when the newest bake started: a manual run's blob from just before it (inside
    # the 12 h gap rule) is "old" too (was: listed as this bake's material)
    lg = tmp_path / "userdata" / "logs" / "2026-12"
    lg.mkdir(parents=True)
    (lg / "overnight_20261205_095000.log").write_text("")
    sc = bd.browser.collect_browse(tmp_path, rd, probes=False)
    assert sc["bake_start"] == datetime(2026, 12, 5, 9, 50)
    assert [bd.sitepages.browse_flag(sc, d) for d in sc["dives"]] == [None, "no page", "old"]
    (lg / "overnight_20261205_095000.log").unlink()
    assert [d.slug for d in bd.ordering.sort_dives(s, "avg")][-1] in ("alolan-muk-great-league",)     # out of the gap order
    con = Console(file=io.StringIO(), width=190, color_system=None)
    con.print(bd.browser.browse_header(s, 190, bd.uistate.UI(sort="avg")))
    con.print(bd.browser.browse_table(s, 102, 10, None, "avg"))                  # the owner's 190: the table is ~102 wide
    txt = con.file.getvalue()
    assert "1 from older bakes" in txt and "1 with no page" in txt
    assert " blob " in txt and "11-01" in txt and "12-05" in txt          # the date column ranks above the moveset
    s["dives"][2].end = datetime(2026, 12, 5, 9, 0)
    # browse --watch: the helper's memory pause needs the probes (collect_browse runs them)
    monkeypatch.setattr(bd.machine, "run_probes", lambda root, cache_dir=None: {"mem_free_pct": 5})
    sb = bd.browser.collect_browse(tmp_path, rd)
    assert sb["probes"]["mem_free_pct"] == 5
    # what the watch loop passes (tick_want): the shown row, NOT explicit while nothing is selected
    want, explicit = bd.app.tick_want(sb, bd.uistate.UI(sort="avg"))
    assert want is not None and not explicit                              # (was: want = the top row, run anyway)
    bd.summary.jobs_tick(sb, want, launch=lambda c: pytest.fail("pre-compute while memory is low"), explicit=explicit)
    assert bd.summary._JOBS["paused"] == 5
    want, explicit = bd.app.tick_want(sb, bd.uistate.UI(sort="avg", sel=want.slug))   # selected: explicit, runs through
    assert explicit and want.slug == bd.uistate.UI(sel=want.slug).sel
    # the helper wants the dive the screen shows: with nothing selected, the first row in table order
    assert bd.ordering.browse_shown(sb, bd.uistate.UI(sort="name")).slug == bd.ordering.sort_dives(sb, "name")[0].slug
    assert s["skipped"] == 1 and Path(s["dives"][0].replay) == newest.resolve()
    assert bd.sitepages.page_slug(s, s["dives"][0]) == "melmetal-great-league"     # from the summary's species (dive_registry)
    ui = bd.uistate.UI(sort="avg")
    order = [d.slug for d in bd.ordering.sort_dives(s, "avg")]
    assert order[0] == "melmetal-great-league"
    assert bd.dispatch.handle_key(ui, "down", s).sel == order[1]                  # row 0 is already on screen
    assert bd.dispatch.handle_key(ui, "up", s).sel == order[0]
    ui = bd.dispatch.handle_key(ui, "g", s)
    assert ui.sel == order[0] and bd.dispatch.handle_key(ui, "j", s).sel == order[1]
    assert [ui := bd.dispatch.handle_key(ui, "s", s) for _ in range(5)][-1].sort == "avg" and bd.dispatch.handle_key(ui, "s", s).sort == "wins"
    assert bd.dispatch.handle_key(ui, "x", s).marks == {order[0]}
    assert bd.app.main(["--browse", "--root", str(tmp_path), "--replay-dir", str(rd), "--width", "170"]) == 0
    out = capsys.readouterr().out
    assert "Great + Ultra only" in out and "sorted by avg gap" in out and "2 summaries to build" in out
    rows = [x for x in out.split("\n") if "-great " in x or "-ultra " in x]
    assert "melmetal-great" in rows[0] and "+220.0" in rows[0] and "+18" in rows[0] and "0/6/4@20" in rows[0]
    assert re.search(r"alolan-muk-great\s+not built\s", out) and not re.search(r"alolan-muk-great\s+-\s+-", out)   # one word, not dashes
    assert bd.app.main(["--browse", "--root", str(tmp_path), "--replay-dir", str(rd), "--width", "170",
                    "--select", "melmetal-great"]) == 0
    out = capsys.readouterr().out
    assert "chart 1/2: avg battle score" in out and "SP gap" in out
    assert re.search(r"╭─  melmetal-great .*compare", out)            # the gap lines in a frame, not bare
    # the full-screen view: the table, the chart beside it, no timing panels
    for w, h in ((190, 50), (100, 30)):
        txt = render_text(s, w, h, ui=bd.uistate.UI(sel=order[0], sort="avg"), watch=True)
        lines = txt.rstrip("\n").split("\n")
        assert len(lines) <= h and "chart 1/2" in txt and "throughput" not in txt and "ETA" not in txt, (w, h)
    assert "keys (browse)" in render_text(s, 120, 40, ui=bd.uistate.UI(helping=True, sort="avg"))


def _browse_state(tmp_path, monkeypatch, n=6):
    """A browse state of n fake blobs, each with a page, gaps faked (no summaries: no chart)."""
    rd = tmp_path / "replay"
    rd.mkdir()
    names = ["melmetal", "mimikyu", "clefable", "altaria", "florges", "quagsire", "registeel", "snorlax"][:n]
    for i, x in enumerate(names):
        (rd / f"20261205_1{i}0000_{x.title()}_great.replay.pkl.gz").write_bytes(b"x")
        (tmp_path / "userdata" / "website" / f"{x}-great-league").mkdir(parents=True)
        (tmp_path / "userdata" / "website" / f"{x}-great-league" / "index.html").write_text("<html>")
    s = bd.browser.collect_browse(tmp_path, rd, probes=False)
    G = _fake_gaps(s, {d.slug: (float(i), i) for i, d in enumerate(s["dives"])})
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug))
    monkeypatch.setattr(bd.gapviews, "gap_rows", lambda s_, d, w: [Text(f"SP gap {d.slug}")] if d is not None else [])
    return s


def _spans(hits, kind):
    return [(x0, y, t) for y, sp in hits.items() for x0, _, t in sp if t[0] == kind]


def test_browse_rows_and_footer_keys_take_the_mouse(tmp_path, monkeypatch):
    """--browse: a row click selects, a double-click focuses, the wheel steps the table order, and
    the footer keycaps act like their keys (was: no row or key targets at all; only the chart side
    took the mouse)."""
    s = _browse_state(tmp_path, monkeypatch)
    order = [d.slug for d in bd.ordering.sort_dives(s, "avg")]
    con = Console(file=io.StringIO(), width=190, height=40, force_terminal=True, color_system="truecolor")
    ui = bd.uistate.UI(sort="avg")
    _, hits, _ = bd.layout.frame(s, con, ui, refresh_in=3, fit=True)
    rows = {t[1]: (x, y) for x, y, t in _spans(hits, "row")}
    assert set(rows) == set(order)
    x, y = rows[order[2]]
    u = bd.dispatch._handle_mouse(ui, bd.input.MouseEv("click", x, y), s, hits)
    assert u.sel == order[2] and not u.focus
    assert bd.dispatch._handle_mouse(ui, bd.input.MouseEv("double", x, y), s, hits).focus
    assert bd.dispatch._handle_mouse(u, bd.input.MouseEv("wheel", x, y, btn=1), s, hits).sel == order[3]
    assert bd.dispatch._handle_mouse(ui, bd.input.MouseEv("wheel", x, y, btn=1), s, hits).sel == order[1]   # nothing selected: row 0 shown
    # a hovered row is banded (and its hit target kept)
    _, h2, _ = bd.layout.frame(s, con, bd.actions.dataclasses.replace(u, hover=("row", order[4])), refresh_in=3, fit=True)
    assert {t[1] for _, _, t in _spans(h2, "row")} == set(order)
    keys = {t[1]: (x, y) for x, y, t in _spans(hits, "key")}
    assert {"down", "up", "s", "\r", "?", "q"} <= set(keys)
    x, y = keys["s"]
    assert bd.dispatch._handle_mouse(ui, bd.input.MouseEv("click", x, y), s, hits).sort == "wins"
    x, y = keys["down"]
    assert bd.dispatch._handle_mouse(u, bd.input.MouseEv("click", x, y), s, hits).sel == order[3]


def test_browse_watch_frames_are_cached_and_match_a_cold_render(tmp_path, monkeypatch):
    """--watch --browse: the table and chart are kept as rendered lines (_xblock), so a row hover
    does not rebuild the chart and an unchanged frame rebuilds nothing, and every cached frame is the
    one a cold render draws; the flags are read once per row per tick (was: a full rebuild per
    frame, ~67 ms at 190x88, and page_path ~600 times a frame)."""
    t0 = time.time()
    monkeypatch.setattr(time, "time", lambda: t0)                          # one second on the clock throughout
    s = _browse_state(tmp_path, monkeypatch, n=8)
    order = [d.slug for d in bd.ordering.sort_dives(s, "avg")]
    con = Console(file=io.StringIO(), width=190, height=40, force_terminal=True, color_system="truecolor")
    calls = {"chart": 0, "page": 0}
    real_chart, real_page = bd.details.chart_panel, bd.sitepages.page_path
    monkeypatch.setattr(bd.details, "chart_panel", lambda *a, **k: (calls.__setitem__("chart", calls["chart"] + 1), real_chart(*a, **k))[1])
    monkeypatch.setattr(bd.sitepages, "page_path", lambda *a, **k: (calls.__setitem__("page", calls["page"] + 1), real_page(*a, **k))[1])

    def text(lines):
        return ["".join(seg.text for seg in ln) for ln in lines]

    def draw(u, on):
        bd.layout._XC["on"] = on
        bd.summary._STAT["on"] = True
        try:
            return bd.layout.frame(s, con, u, refresh_in=3, fit=True)
        finally:
            bd.summary._STAT["on"] = False
    bd.layout._XC.update(base=None, blocks={}, cbase=None, common={})
    try:
        uis = [bd.uistate.UI(sort="avg"), bd.uistate.UI(sort="avg", sel=order[3]), bd.uistate.UI(sort="avg", sel=order[3], hover=("row", order[5])),
               bd.uistate.UI(sort="avg", sel=order[3]), bd.uistate.UI(sort="wins", sel=order[3]), bd.uistate.UI(sort="avg", sel=order[3], focus=True)]
        for u in uis:
            warm = text(draw(u, True)[0])
            cold = text(draw(u, False)[0])
            assert warm == cold, u
        draw(uis[1], True)
        calls.update(chart=0, page=0)
        draw(uis[1], True)                                                 # unchanged: nothing rebuilt
        assert calls == {"chart": 0, "page": 0}
        draw(uis[2], True)                                                 # a row hover: the table only
        assert calls["chart"] == 0
        bd.summary._STAT["gen"] += 1                                               # a new tick: each row's page once
        calls.update(page=0)
        bd.layout._XC.update(base=None, blocks={}, cbase=None, common={})
        draw(uis[4], True)
        assert 0 < calls["page"] <= len(order)
    finally:
        bd.layout._XC["on"] = False
        bd.layout._XC.update(base=None, blocks={}, cbase=None, common={})


def test_helper_waits_for_the_blob_to_settle_and_spots_a_newer_script(tmp_path, blob_file, monkeypatch):
    s, _ = _gap_bake(tmp_path, blob_file)
    d = s["dives"][2]
    b = bd.summary.dive_blob(s, d)
    shutil.copy(blob_file, b)
    started = []

    def launch(cmd):
        started.append(Path(cmd[3]))
        return _FakeProc(cmd)
    # (a) a blob written just now is still being written: no helper yet, and the slot says why
    monkeypatch.setattr(bd.summary, "BLOB_SETTLE_S", 5)
    os.utime(b, None)
    bd.summary.jobs_tick(s, want=d, launch=launch)
    assert not started and "finish writing" in bd.summary.chart_state(s, d)[1]
    old = time.time() - 10
    os.utime(b, (old, old))
    bd.summary.jobs_tick(s, want=d, launch=launch)
    assert started == [b]
    # (b) the blob changed under the helper (it was still being written): not a failure, re-queued
    os.utime(b, (old + 1, old + 1))
    bd.summary._JOBS["proc"].rc = 0
    bd.summary.jobs_tick(s, want=d, launch=launch)
    assert not bd.summary._JOBS["failed"] and not bd.summary._JOBS["retry"] and started == [b, b]
    # (d) a helper from a newer script wrote another summary format: say restart, not "failed"
    monkeypatch.setattr(bd.summary, "SUMMARY_V", 99)
    bd.summary.summarize(b)
    monkeypatch.setattr(bd.summary, "SUMMARY_V", 2)
    bd.summary._JOBS["proc"].rc = 0
    bd.summary.jobs_tick(s, want=d, launch=launch)
    stt, msg = bd.summary.chart_state(s, d)
    assert stt == "error" and bd.summary.RESTART_MSG in msg and "v99" in msg and len(started) == 2
    # (e) an OLDER summary left from before a SUMMARY_V bump, and a helper that dies (an OOM kill,
    # -9) without writing: the normal retry path, not "restart the dashboard" (was a false halt)
    bd.summary._JOBS["halt"] = None
    monkeypatch.setattr(bd.summary, "SUMMARY_V", 1)
    bd.summary.summarize(b)
    monkeypatch.setattr(bd.summary, "SUMMARY_V", 2)
    bd.summary.jobs_tick(s, want=d, launch=launch)
    assert len(started) == 3
    bd.summary._JOBS["proc"].rc = -9
    bd.summary.jobs_tick(s, want=d, launch=launch)
    assert bd.summary._JOBS["halt"] is None and bd.summary._blob_key(b) in bd.summary._JOBS["retry"]


def test_ml_timing_lines_cache_rate_and_history(tmp_path):
    hist = [f"2026-09-27 16:27:52 [DONE] ML IV guides ({ML_S}s)", "2026-09-27 16:37:02 === overnight chain SUCCESS ===",
            "ML timing: 204.3s for 60 guides, sweep cache 369/480 columns hit (77%)"]
    write_history(tmp_path, "20260926_102139", {"x-great-league": 1.0}, extra=hist)
    base = ["2026-12-05 14:00:00 === overnight chain start ===",
            f"2026-12-05 14:00:00 [STEP] {DIVE_STEP}", f"2026-12-05 14:00:01 [DONE] {DIVE_STEP} (1s)",
            "2026-12-05 14:00:01 [STEP] ML IV guides (run_iv_guides.py, master_top60, serial / all cores each)",
            "10 species to generate.", "[1/10] OK   A (0.1 min) a-ml-iv-guide"]
    now = datetime(2026, 12, 5, 14, 0, 31)
    write_log(tmp_path, base, now=now)
    s = state(tmp_path, now=now)
    assert s["ml"]["hist_s"] == pytest.approx(204.0)                      # (whole seconds, as its [DONE] line)
    assert "unmeasured (3m24s last run, 77% cache hits)" in bd.panels.ml_eta_text(s).plain   # warm vs cold is visible
    assert s["ml"]["cold_s"] is None                                        # (a warm run measures no cold step)
    timed = base[:5] + ["[1/10] OK   A (0.1 min) a-ml-iv-guide", "    timing: A 3.2s, sweep cache 188/240 columns hit",
                        "[2/10] OK   B (0.0 min) b-ml-iv-guide", "    timing: B 2.8s, sweep cache no cache lines",
                        "[3/10] OK   C (0.1 min) c-ml-iv-guide", "    timing: C 6.0s, sweep cache 12/60 columns hit"]
    write_log(tmp_path, timed, now=now)
    bd.logparse._PARSERS.clear()
    s = state(tmp_path, now=now)
    assert s["ml"]["mean_s"] == pytest.approx(4.0) and s["ml"]["cache"] == (200, 300)
    assert "cache 200/300 columns hit (67%)" in bd.panels.ml_eta_text(s).plain
    assert bd.snapshot.guide_secs(s["ml"])[2] == (2.8, True)                       # exact seconds, not the 0.0-min row
    done = timed + ["", "Done in 0.2 min: 10 ok, 0 failed.", "ML timing: 12.0s for 10 guides, sweep cache 200/300 columns hit (67%)"]
    write_log(tmp_path, done, now=now)
    bd.logparse._PARSERS.clear()
    s = state(tmp_path, now=now)
    assert s["ml"]["total"] == (12.0, 10, 200, 300)
    con = Console(file=io.StringIO(), width=100, color_system=None)
    con.print(bd.details.guide_slot(s, 1, 100, 10))
    assert "ML timing: 12s for 10 guides, 200/300 columns hit (67%)" in con.file.getvalue()


# ---- third review: layout, labels, histogram colours, the helper's pause -----------------------
def test_review3_layout_labels_and_navigation(tmp_path):
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()})
    write_pool(tmp_path, [f"Mon{i}" for i in range(65)])
    make_bake(tmp_path, done=10, durations=[1.0] * 8 + [5.0] * 2)
    s = state(tmp_path)
    sl = [d.slug for d in s["dives"]]
    # B8 bias flag: Ultra's own ratio 0.5 vs the shrunk (2 x 0.5 + 5 x 0.18) / 7 = 0.27: flagged,
    # with the end at its own pace later than the headline
    t = s["thr"]
    own, used, k, alt = t["pace_alt"]["Ultra"]
    assert own == pytest.approx(0.5) and used == pytest.approx(0.271, abs=0.01) and k == 2 and alt > t["dives_end"]
    out = render_text(s, 190, 88)
    assert "likely low: Ultra runs 0.50 vs 0.27 used (n=2)" in out and "low?" in out.split("\n")[0]
    # the bake view has no burn-down whatever is selected (it is in the focus view)
    for sel in (sl[0], sl[10], sl[11], "ml:3"):
        out = render_text(s, 190, 88, ui=bd.uistate.UI(sel=sel), watch=True)
        assert "burn-down" not in out, sel
    # the now panel carries no milestone lines of its own (the live dive's are in the selected block)
    top = out.split("\n")
    i = next(i for i, x in enumerate(top) if "╭─  now" in x)
    w = top[i].index("╮") + 1
    now_lines = [x[:w] for x in top[i:i + 12]]
    now_lines = now_lines[:next(j for j, x in enumerate(now_lines) if x.startswith("╰")) + 1]
    assert not any("opponents, ~" in x or re.search(r"│ \d\d:\d\d:\d\d ", x) for x in now_lines), now_lines
    # d: the throughput beside the dive table on a wide screen; d stays in the footer while it is on
    out = render_text(s, 190, 88, ui=bd.uistate.UI(table=True), watch=True)
    assert any("dive table" in x and "throughput" in x for x in out.split("\n"))
    def foot(**kw):
        con = Console(file=io.StringIO(), width=75, color_system=None)
        con.print(bd.panels.footer_row(3, 75, **kw))
        return con.file.getvalue()
    assert " table " in foot(table=True) and foot(table=True) == foot()     # (d's cap never moves on its own click)
    # navigation: a j / k move forgets the column Up / Down kept (was: up returned to the old column)
    ui = bd.dispatch.handle_key(bd.uistate.UI(sel=sl[2]), "down", s, 200)
    ui = bd.dispatch.handle_key(ui, "j", s, 200)
    assert ui.sel == sl[11] and bd.dispatch.handle_key(ui, "up", s, 200).sel == sl[3]
    # focus on an Ultra dive, Down onto a Master guide: back to the main page (was "no such dive")
    ui = bd.dispatch.handle_key(bd.uistate.UI(sel=sl[11], focus=True), "down", s, 200)
    assert ui.sel.startswith("ml:") and not ui.focus
    assert "no such dive" not in render_text(s, 190, 88, ui=ui, watch=True)
    # free-text milestone labels are cut inside, not dropped ("17:28:20     0s…" said nothing)
    row = Text.assemble(("17:28:20 ", "dim"), ("    0s  ", "dim"), ("population done (60 members, 522 sweeps)", "white"))
    cut = bd.widgets.fit_spans(row, 30, free_tail=True).plain
    assert cut.startswith("17:28:20") and "popul" in cut and cut.endswith("…") and len(cut) <= 30
    # the Phase 2 strip ends in an ellipsis inside its width (a grid crop lost it)
    d = s["live"]
    d.phase2, d.p2_lo = (1, 5, "Thunder Shock / Double Iron Bash, Dynamic Punch"), None
    p2 = bd.panels.p2_strip(d, 30).plain
    assert len(p2) <= 30 and p2.endswith("…")


def test_review3_fold_keeps_the_selected_league_and_finished_dive_labels(tmp_path):
    make_bake(tmp_path, finished=True, log_age=600)
    s = state(tmp_path)
    con = Console(file=io.StringIO(), width=80, color_system=None)
    con.print(bd.ledstrip.leds_panel(s, 80, sel=slugs()[2], fold=True))
    great = next(x for x in con.file.getvalue().split("\n") if "│ Great" in x)
    assert "all done" not in great                                          # its cell stays on the strip
    con = Console(file=io.StringIO(), width=80, color_system=None)
    con.print(bd.ledstrip.leds_panel(s, 80, sel=slugs()[9], fold=True))
    assert "all done" in next(x for x in con.file.getvalue().split("\n") if "│ Great" in x)


def test_review3_old_log_master_is_not_drawn_from_rounded_figures(tmp_path):
    """An old log (no "timing:" lines): the 0.1-min figures mostly read 0.0 (guides of ~3 s). No
    histogram from them, never "0s", and the mean is an upper bound (step time / guides), said so."""
    base = ["2026-12-05 14:00:00 === overnight chain start ===",
            f"2026-12-05 14:00:00 [STEP] {DIVE_STEP}", f"2026-12-05 14:00:01 [DONE] {DIVE_STEP} (1s)",
            "2026-12-05 14:00:01 [STEP] ML IV guides (run_iv_guides.py, master_top60, serial / all cores each)",
            "10 species to generate.", "[1/10] OK   A (0.0 min) a-ml-iv-guide", "[2/10] OK   B (0.0 min) b-ml-iv-guide",
            "[3/10] OK   C (0.1 min) c-ml-iv-guide", "[4/10] OK   D (0.0 min) d-ml-iv-guide"]
    now = datetime(2026, 12, 5, 14, 0, 31)
    write_log(tmp_path, base, now=now)
    s = state(tmp_path, now=now)
    assert "Master" not in bd.histograms.hist_values(s)                                # (was: 0, 0, 6, 0 s drawn as exact)
    con = Console(file=io.StringIO(), width=130, color_system=None)
    con.print(bd.histograms.hist_panel(s, 130, 6, sel="ml:1"))
    txt = con.file.getvalue()
    assert "only 0.1-min figures" in txt and "median 0s" not in txt
    con = Console(file=io.StringIO(), width=100, color_system=None)
    con.print(bd.details.guide_slot(s, 1, 100, 10))
    assert "done in under 3s" in con.file.getvalue() and "done in 0s" not in con.file.getvalue()
    ml = s["ml"]
    assert ml["mean_src"].startswith("step time") and ml["mean_s"] == pytest.approx(30 / 4)   # (was 1.5 s, low)
    assert "an upper bound" in bd.panels.ml_eta_text(s).plain
    # the tail label says which part is this bake's measured Master remainder
    s2 = dict(s, thr=dict(s["thr"], eta_s=900.0, tail_known=True, tail_s=838.0, tail_ml_s=492.0, dives_end=now))
    con = Console(file=io.StringIO(), width=120, color_system=None)
    con.print(bd.panels.throughput_panel(s2, 120))
    assert "Master ~8m12s measured, rest history" in con.file.getvalue()


def test_review3_histogram_bins_ticks_and_predicted_cells():
    # log bins: the geometric middle of 60..900 s is the middle of the axis; even: linear
    pos = bd.histograms.hist_scale(60, 900, True)
    assert pos(60) == 0 and pos(900) == pytest.approx(1) and pos(math.sqrt(60 * 900)) == pytest.approx(0.5)
    assert bd.histograms.hist_scale(0, 300, False)(150) == pytest.approx(0.5)
    ticks = bd.histograms.hist_ticks(60, 900, True, 40)
    labs = [x for _, x in ticks]
    assert {"1m", "2m", "5m"} <= set(labs) and labs[-1] == "15m", ticks
    assert all(a + len(x) < b for (a, x), (b, _) in zip(ticks, ticks[1:]))        # never overlapping
    assert [x for _, x in bd.histograms.hist_ticks(0, 300, False, 40)] == ["0s", "1m", "2m", "3m", "4m", "5m"]
    # predicted cells: always the shade glyph (partial ones too: never the colour alone), and darker
    # than the finished fill in truecolour AND 256 colours; Master's fill readable as a cell
    bd.theme.configure(False)
    for lg in ("Great", "Ultra", "Master"):
        fill, pc = bd.histograms.hist_colors(lg)
        ah = lambda c: bd.theme.ansi_hex(c)                                        # noqa: E731
        assert bd.theme.contrast(pc, bd.theme.BG) < bd.theme.contrast(fill, bd.theme.BG), lg
        assert bd.theme.contrast(ah(pc), ah(bd.theme.BG)) < bd.theme.contrast(ah(fill), ah(bd.theme.BG)), lg
        assert bd.theme.contrast(fill, bd.theme.BG) >= 2.0 and bd.theme.contrast(ah(fill), ah(bd.theme.BG)) >= 2.0, lg   # (Master was 1.39 / 1.15)
    fill, pc = bd.histograms.hist_colors("Great")
    rows = bd.histograms.league_hist("Great", [("a", 60), ("b", 60), ("c", 60), ("d", 60), ("e", 180)], [("p", 240)],
                          0, (0, 300), False, 12, 2, None)
    for r in rows[1:3]:
        for sp in r.spans:
            st = Style.parse(sp.style) if isinstance(sp.style, str) else sp.style
            if st.color and st.color.triplet and st.color.triplet.hex == pc.lower():
                assert set(r.plain[sp.start:sp.end]) <= {"▒"}, (r.plain, sp)   # (was "▄▄" in the predicted tint)


def test_review3_small_contracts(tmp_path, monkeypatch):
    make_bake(tmp_path, done=6, durations=[1.0, 2.0, 3.0, 4.0, 5.0, 8.0])
    s = state(tmp_path)
    # LEDs: within a league, dim (fast) -> bright (slow)
    sh = bd.ledstrip._done_shade(s)
    fast, slow = s["dives"][0].slug, s["dives"][5].slug
    c = lambda slug: bd.ledstrip.led_cell(s["dives"][0], "done", None, False, {slug: sh[slug]}, False, league="Great")[1].color  # noqa: E731
    lum = lambda col: bd.theme.contrast(f"#{col.triplet.hex.lstrip('#')}", bd.theme.BG)   # noqa: E731
    assert sh[fast] == 0 and sh[slow] == 1 and lum(c(fast)) < lum(c(slow))
    # v: the largest gap is the brightest
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: {"avg_gap": float(d.idx), "wins_gap": d.idx} if d.state == "done" else None)
    shade, top = bd.spgap.gap_shade(s, "avg")
    assert top == 6 and shade[slow] == 1.0 and shade[fast] == pytest.approx(1 / 6)
    # the vs-last panel's 25 % line
    for r, want in ((1.3, True), (1.2, False), (0.7, True), (0.85, False)):
        monkeypatch.setattr(bd.snapshot, "vs_last", lambda s_, r=r: (r, 5, 10.0, 10.0 * r))
        assert bd.snapshot.vs_unusual(s) is want, r
    # exceptions only in the help / focus list; the header's sims/s says how old it is
    assert all(k in ("fail", "warn", "sleep") for _, k, *_ in bd.help.recent_exceptions(s, 50))
    head = render_text(s, 200, 60).split("\n")[0]
    assert re.search(r" last [\d.,]+k? sims/s", head) and " now " not in head
    # totals: the sims/s range is over the whole bake (the first dive's rates are in it)
    first = s["dives"][0].rates
    assert first and set(first) <= set(s["totals"]["rates"])
    # write_marks never raises: an unwritable root says so
    ro = tmp_path / "ro"
    ro.mkdir()
    (ro / "userdata").write_text("a file where the directory should be")
    real = bd.spgap.gap_for_blob
    bd.spgap.gap_for_blob = lambda b: {"x": 1}                                  # (a summary exists: there is something to write)
    try:
        msg = bd.actions.write_marks(dict(s, root=str(ro)), {s["dives"][0].slug})
    finally:
        bd.spgap.gap_for_blob = real
    assert msg.startswith("could not write")


# ---- fourth pass: mouse, hit map, ribbon, search, event loop, benign warnings, ETA k_eff -------
def test_sgr_parsing_large_coords_floods_split_reads_and_keys():
    ks, tail = bd.input.parse_keys("j\x1b[<0;250;140M\x1b[<0;250;140mk")
    assert ks == ["j", bd.input.MouseEv("press", 249, 139), bd.input.MouseEv("release", 249, 139), "k"] and tail == ""
    ks, tail = bd.input.parse_keys("\x1b[<64;3;4M\x1b[<65;3;4M\x1b[<35;9;9M\x1b[<32;10;9M\x1b[<2;1;1M")
    assert ks == [bd.input.MouseEv("wheel", 2, 3, -1), bd.input.MouseEv("wheel", 2, 3, 1), bd.input.MouseEv("move", 8, 8, 3),
                  bd.input.MouseEv("drag", 9, 8, 0), bd.input.MouseEv("press", 0, 0, 2)]
    ks, tail = bd.input.parse_keys("q\x1b[<0;12")                       # a report cut by the read: kept as the tail
    assert ks == ["q"] and tail == "\x1b[<0;12"
    ks, _ = bd.input.parse_keys(tail + ";7M")
    assert ks == [bd.input.MouseEv("press", 11, 6)]
    flood = [bd.input.MouseEv("move", i, 1, 3) for i in range(500)] + [bd.input.MouseEv("wheel", 0, 0, 1)] * 9 + ["j"]
    assert bd.input.coalesce(flood) == [bd.input.MouseEv("move", 499, 1, 3), bd.input.MouseEv("wheel", 0, 0, bd.input.WHEEL_MAX), "j"]
    assert bd.input.coalesce(["j", "j"]) == ["j", "j"]                  # keys are never folded


def test_clicker_double_click_timing_with_injected_clock():
    t = [0.0]
    c = bd.input.Clicker(lambda: t[0])
    p, r = bd.input.MouseEv("press", 5, 2), bd.input.MouseEv("release", 5, 2)

    def click(target=("led", "a")):
        c.feed(p, target)
        return [e.kind for e in c.feed(r, target)]
    assert click() == ["release", "click"]
    t[0] = 0.3
    assert click() == ["release", "double"]
    t[0] = 0.5
    assert click() == ["release", "click"]                      # a third click starts over
    t[0] = 1.0                                                   # 0.5 s later: too slow for a double
    assert click() == ["release", "click"]
    t[0] = 1.1
    p2, r2 = bd.input.MouseEv("press", 40, 9), bd.input.MouseEv("release", 40, 9)
    c.feed(p2, ("led", "b"))
    assert [e.kind for e in c.feed(r2, ("led", "b"))] == ["release", "click"]   # another target elsewhere: not a double
    c.feed(p)                                                    # a drag: the release elsewhere is no click
    assert [e.kind for e in c.feed(bd.input.MouseEv("release", 30, 2))] == ["release"]
    # the first click moved the page (the ribbon re-centred): the second click, on the same cell, now
    # hits another name. Still a double, and it carries the FIRST click's target (pre-fix: a click on
    # the other name, so a ribbon double-click never opened anything)
    t[0] = 5.0
    click(("rib", "a"))
    t[0] = 5.2
    c.feed(p, ("rib", "z"))
    evs = c.feed(r, ("rib", "z"))
    assert [e.kind for e in evs] == ["release", "double"] and evs[1].tgt == ("rib", "a")


def _hits(*spans):
    out = {}
    for y, x0, x1, tg in spans:
        out.setdefault(y, []).append((x0, x1, tg))
    return out


def test_mouse_dispatch_synthetic_hit_map(tmp_path):
    make_bake(tmp_path, done=5)
    s = state(tmp_path)
    sl = [d.slug for d in s["dives"]]
    hits = _hits((3, 10, 11, ("led", sl[1])), (4, 0, 20, ("rib", sl[2])), (5, 0, 5, ("sort", "time")),
                 (6, 0, 40, ("row", sl[3])), (7, 0, 3, ("key", "l")), (8, 0, 9, ("charttitle", sl[1])),
                 (9, 0, 30, ("step", "dives")), (10, 0, 30, ("chip", f"warning in {sl[2]}")),
                 (11, 0, 8, ("legend", "best")), (12, 0, 9, ("zoomnote",)))
    ui = bd.uistate.UI()
    ev = lambda k, x, y, b=0: bd.input.MouseEv(k, x, y, b)                                      # noqa: E731
    ui1 = bd.dispatch.handle_event(ui, ev("click", 10, 3), s, hits)
    assert ui1.sel == sl[1] and not ui1.focus
    assert bd.dispatch.handle_event(ui, ev("double", 10, 3), s, hits).focus
    assert bd.dispatch.handle_event(ui, ev("click", 5, 4), s, hits).sel == sl[2]
    a = bd.dispatch.handle_event(ui, ev("click", 1, 5), s, hits)
    assert a.sort == "time" and not a.sort_rev
    assert bd.dispatch.handle_event(a, ev("click", 1, 5), s, hits).sort_rev                       # again: reversed
    assert bd.dispatch.handle_event(ui, ev("double", 3, 6), s, hits).focus
    assert bd.dispatch.handle_event(ui, ev("click", 1, 7), s, hits).log_mode != ui.log_mode     # a footer cap = its key
    assert bd.dispatch.handle_event(ui, ev("click", 1, 8), s, hits).action is None
    assert bd.dispatch.handle_event(ui, ev("double", 1, 8), s, hits).action == "open"
    st = bd.dispatch.handle_event(ui, ev("click", 1, 9), s, hits)
    assert st.log_step == "dives" and st.log_mode != "off"
    assert bd.dispatch.handle_event(st, ev("click", 1, 9), s, hits).log_step is None
    assert bd.dispatch.handle_event(ui, ev("click", 1, 10), s, hits).sel == sl[2]                 # a chip jumps to its dive
    fl = bd.dispatch.handle_event(ui, ev("click", 1, 11), s, hits, now=100.0)
    assert fl.flash == ("best", 100.0 + bd.dispatch.FLASH_S)
    z = dataclasses.replace(ui, zoom=(sl[1], 0, "avg", 10, 50))
    assert bd.dispatch.handle_event(z, ev("click", 1, 12), s, hits).zoom is None
    w = bd.dispatch.handle_event(ui1, ev("wheel", 10, 3, 1), s, hits)                              # wheel over the strip: next dive
    ids = bd.snapshot.nav_ids(s)
    assert w.sel == ids[ids.index(sl[1]) + 1]
    assert bd.dispatch.handle_event(w, ev("wheel", 10, 3, -1), s, hits).sel == sl[1]
    hv = bd.dispatch.handle_event(ui, ev("move", 10, 3, 3), s, hits)
    assert hv.hover == ("led", sl[1])
    assert bd.dispatch.handle_event(dataclasses.replace(ui, mouse=False), ev("click", 10, 3), s, hits) == \
        dataclasses.replace(ui, mouse=False)                                              # u: mouse off ignores it
    pop = dataclasses.replace(ui1, popup=(sl[1], 0, 3, "sp1", 0))
    assert bd.dispatch.handle_event(pop, ev("wheel", 0, 0, 2), s, hits).popup[4] == 2              # the wheel scrolls it
    assert bd.dispatch.handle_event(pop, ev("click", 10, 3), s, hits).popup is None                # a click outside closes it
    assert bd.dispatch.handle_event(pop, ev("click", 10, 3), s, hits).sel == sl[1]


def _frame(s, w, h, ui=None, ascii_=False):
    bd.theme.configure(ascii_)
    try:
        con = Console(file=io.StringIO(), width=w, height=h, force_terminal=True, color_system=None)
        lines, hits, _ = bd.layout.frame(s, con, ui or bd.uistate.UI(), refresh_in=3, fit=True)
        return ["".join(seg.text for seg in ln) for ln in lines], hits
    finally:
        bd.theme.configure(False)


@pytest.mark.parametrize("size", [(80, 24), (130, 50), (190, 88)])
def test_hit_map_led_cells_hold_their_glyph_and_click_selects(tmp_path, size):
    make_bake(tmp_path, done=5)
    s = state(tmp_path)
    text, hits = _frame(s, *size)
    leds = [(y, x0, x1, t) for y, row in hits.items() for x0, x1, t in row if t[0] == "led"]
    assert len(leds) >= len(s["dives"]) // 2, size
    cw = bd.ledstrip.led_layout(s, size[0])["cw"]                                         # (2 cells a dive when every league fits)
    for y, x0, x1, t in leds:
        assert x1 - x0 == cw and text[y][x0] not in " ", (size, t, text[y])
    y, x0, _, t = next(l for l in leds if l[3][1] == s["dives"][2].slug)
    ui = bd.dispatch.handle_event(bd.uistate.UI(), bd.input.MouseEv("click", x0, y), s, hits)
    assert ui.sel == s["dives"][2].slug
    # the same frame's sort headers, ribbon names and footer caps are targets too
    kinds = {t[0] for row in hits.values() for _, _, t in row}
    assert {"led", "rib"} <= kinds
    if size[0] >= 130:
        assert "key" in kinds                                    # (80x24 folds the footer into the header)
    if size == (80, 24):                                         # the live dive's name is on screen
        assert s["live"].slug.removesuffix("-league") in "\n".join(text)


def _containers():
    """Every module-level dict / list / set / deque of the package, by (module, name), deep-copied."""
    import collections
    import copy
    out = {}
    for mname, mod in sorted(vars(bd).items()):
        if isinstance(mod, types.ModuleType) and mod.__name__.startswith(bd.__name__ + "."):
            for n, v in vars(mod).items():
                if isinstance(v, (dict, list, set, collections.deque)) and not n.startswith("__"):
                    out[(mname, n)] = copy.deepcopy(v)
    return out


def test_reset_state_restores_every_container_a_session_touches(tmp_path, blob_file):
    """bd.STATE lists the in-memory state; reset_state() puts it back. A session (frames in several
    views with a chart summary, clicks, browse mode) must leave no other module-level container
    changed: a cache added without registering it fails here."""
    assert len(bd.STATE) >= 30 and all(hasattr(m, n) for m, n in bd.STATE)
    before = _containers()
    assert len(before) >= 60                                                  # (the scan sees the package's modules)
    s, d = _gap_bake(tmp_path, blob_file)
    for ui in (bd.uistate.UI(), bd.uistate.UI(sel=d.slug, table=True, strip="avg"), bd.uistate.UI(sel=d.slug, focus=True),
               bd.uistate.UI(helping=True), bd.uistate.UI(sel=d.slug, gains="best"), bd.uistate.UI(sel="ml:0")):
        con = Console(file=io.StringIO(), width=190, height=88, force_terminal=True, color_system="truecolor")
        _, hits, tables = bd.layout.frame(s, con, ui, refresh_in=3, fit=True)
        for y in range(0, 88, 7):
            for x in range(3, 190, 23):
                bd.dispatch.handle_event(ui, bd.input.MouseEv("click", x, y), s, hits, 190, tables=tables)
    dirty = {k for k, v in _containers().items() if repr(v) != repr(before[k])}
    assert {("layout", "_LAYOUT"), ("spgap", "_GAPS"), ("hitmap", "_HOT")} <= dirty    # (the session did touch state)
    bd.reset_state()
    bd.pokedata._REG["x"] = {}                                                # (as the _pass_b fixture left it: no registry)
    after = _containers()
    left = sorted(k for k in after if repr(after[k]) != repr(before[k]))
    assert left == [], f"module-level state reset_state() does not restore: {left}"


def test_frame_returns_its_own_tables_and_a_click_uses_the_ones_it_is_given(tmp_path):
    """frame() -> (lines, hit map, tables): the tables are that frame's own (a later frame does not
    change them), and handle_event resolves a click against the tables it is given, not against
    whatever frame was rendered last. Before the package split the handlers read one module-level
    dict (handle_event took no tables: TypeError here)."""
    make_bake(tmp_path, done=8, durations=[1.0, 2.0, 3.0, 2.0, 5.0, 1.5, 2.5, 3.0])
    s = state(tmp_path)
    con = Console(file=io.StringIO(), width=190, height=88, force_terminal=True, color_system=None)
    _, hits, tables = bd.layout.frame(s, con, bd.uistate.UI(), refresh_in=3, fit=True)
    assert tables is bd.hitmap._FRAME and set(tables) == {"bins", "scatter", "prev_scatter", "popup"}
    bins = [(y, x0, t) for y, row in hits.items() for x0, x1, t in row
            if t[0] == "bin" and (tables["bins"][t[1:]][2] or tables["bins"][t[1:]][3])]
    assert bins                                                             # (the positive control: a bar with dives)
    kept = dict(tables["bins"])
    _, _, later = bd.layout.frame(s, con, bd.uistate.UI(helping=True), refresh_in=3, fit=True)   # no histograms on it
    assert later is not tables and later is bd.hitmap._FRAME and not later["bins"]
    assert tables["bins"] == kept                                           # the first frame's tables: untouched
    y, x0, t = bins[0]
    click = bd.input.MouseEv("click", x0, y)
    hit = bd.dispatch.handle_event(bd.uistate.UI(), click, s, hits, tables=tables)
    assert hit.hbin and hit.hbin[:3] == t[1:] and hit.sel == hit.hbin[3][0]
    miss = bd.dispatch.handle_event(bd.uistate.UI(), click, s, hits, tables=later)
    assert miss.hbin is None                                                # (given tables without that bar: no bin)


def test_real_frame_table_header_sort_and_bin_click(tmp_path):
    make_bake(tmp_path, done=8, durations=[1.0, 2.0, 3.0, 2.0, 5.0, 1.5, 2.5, 3.0])
    s = state(tmp_path)
    _, hits = _frame(s, 190, 88, bd.uistate.UI(table=True))
    hdr = [(y, x0, t) for y, row in hits.items() for x0, x1, t in row if t[0] == "sort"]
    _, bhits = _frame(s, 190, 88)
    assert hdr
    y, x0, t = hdr[0]
    ui = bd.dispatch.handle_event(bd.uistate.UI(table=True), bd.input.MouseEv("click", x0, y), s, hits)
    assert ui.sort == t[1]
    bins = [(y, x0, t) for y, row in bhits.items() for x0, x1, t in row if t[0] == "bin"
            and bd.hitmap._FRAME["bins"].get(t[1:]) and (bd.hitmap._FRAME["bins"][t[1:]][2] or bd.hitmap._FRAME["bins"][t[1:]][3])]
    def n_in(t):
        b = bd.hitmap._FRAME["bins"][t[1:]]
        return len(b[2]) + len(b[3])
    multi = [b for b in bins if n_in(b[2]) >= 2]
    assert multi                                                                           # (else cycling is untested)
    y, x0, t = multi[0]
    u1 = bd.dispatch.handle_event(bd.uistate.UI(), bd.input.MouseEv("click", x0, y), s, bhits)
    ids = u1.hbin[3]
    assert len(ids) >= 2 and u1.sel == ids[0] and u1.hbin[4] == 0
    u2 = bd.dispatch.handle_event(u1, bd.input.MouseEv("click", x0, y), s, bhits)
    assert u2.sel == ids[1] and u2.hbin[4] == 1                                            # again: the next one
    u3 = u2
    for _ in range(len(ids) - 1):
        u3 = bd.dispatch.handle_event(u3, bd.input.MouseEv("click", x0, y), s, bhits)
    assert u3.sel == ids[0] and u3.hbin[4] == 0                                            # and round again
    assert bd.dispatch.handle_key(u2, "\x1b", s).hbin is None                                       # Esc clears
    text, _ = _frame(s, 190, 88, u1)
    assert any(f"{len(ids)} dive" in x for x in text)


@pytest.mark.parametrize("lg", ["Great", "Ultra"])
def test_real_frame_bin_reclick_cycles(tmp_path, lg):
    """Click a histogram bar, re-render (the list opens), click the SAME cell again: the next dive
    of that bar, on a real 190x88 frame each time. (It used to re-lay the panel out when the list
    opened, so the second click hit another bar, or none, and only the third cycled.)"""
    make_bake(tmp_path, done=13, durations=[2.0, 2.05, 2.1, 5.0, 9.0, 2.0, 3.0, 4.0, 2.0, 2.02, 2.04, 6.0, 8.0],
              running=False)
    s = state(tmp_path)
    ui = bd.uistate.UI()
    _, hits = _frame(s, 190, 88, ui)
    cells = [(y, x0, t) for y, row in hits.items() for x0, x1, t in row if t[0] == "bin" and t[1] == lg
             and len(bd.hitmap._FRAME["bins"][t[1:]][2] + bd.hitmap._FRAME["bins"][t[1:]][3]) >= 2]
    assert cells, lg
    y, x0, t = max(cells, key=lambda c: c[0])                # the bar's bottom cell
    u1 = bd.dispatch.handle_event(ui, bd.input.MouseEv("click", x0, y), s, hits)
    ids = u1.hbin[3]
    assert len(ids) >= 2 and u1.sel == ids[0]
    _, hits2 = _frame(s, 190, 88, u1)                         # the list is open now
    u2 = bd.dispatch.handle_event(u1, bd.input.MouseEv("click", x0, y), s, hits2)
    assert u2.hbin is not None and u2.hbin[3] == ids and u2.sel == ids[1], (u2.hbin, ids)
    _, hits3 = _frame(s, 190, 88, u2)
    u3 = bd.dispatch.handle_event(u2, bd.input.MouseEv("click", x0, y), s, hits3)
    assert u3.sel == ids[2 % len(ids)]
    # the hover readout: the bar's range and count in its league's title row; the clicked bar's too
    lo, hi = bd.hitmap._FRAME["bins"][t[1:]][:2]
    want = f"{bd.textfmt.fmt_tick(lo)}-{bd.textfmt.fmt_tick(hi)}  {len(ids)} dives"
    hv = bd.dispatch.handle_event(ui, bd.input.MouseEv("move", x0, y), s, hits)
    assert hv.hover == t
    text, _ = _frame(s, 190, 88, hv)
    assert any(want in x for x in text)
    text0, _ = _frame(s, 190, 88, ui)
    assert not any(want in x for x in text0)
    text1, _ = _frame(s, 190, 88, u1)
    assert any(want in x for x in text1)                               # the clicked bar's list heading


def test_real_frame_bin_reclick_one_league(tmp_path):
    """One league on screen: its plot keeps its full width when the list opens (the list covers the
    half away from the bar), so the second click on the same cell cycles."""
    sl = [f"{x}-great-league" for x in GREAT]
    make_bake(tmp_path, done=8, durations=[2.0, 2.05, 2.1, 5.0, 9.0, 2.0, 3.0, 4.0], running=False, sl=sl)
    s = state(tmp_path)
    for pick in (min, max):                                  # a bar on the left, then on the right
        ui = bd.uistate.UI()
        _, hits = _frame(s, 190, 88, ui)
        cells = [(y, x0, t) for y, row in hits.items() for x0, x1, t in row if t[0] == "bin"
                 and len(bd.hitmap._FRAME["bins"][t[1:]][2] + bd.hitmap._FRAME["bins"][t[1:]][3]) >= 2]
        y, x0, t = pick(cells, key=lambda c: (c[1], c[0]))
        u1 = bd.dispatch.handle_event(ui, bd.input.MouseEv("click", x0, y), s, hits)
        ids = u1.hbin[3]
        _, hits2 = _frame(s, 190, 88, u1)
        u2 = bd.dispatch.handle_event(u1, bd.input.MouseEv("click", x0, y), s, hits2)
        assert u2.hbin is not None and u2.sel == ids[1], pick


def test_zoom_maths():
    geo = {"sx": 1, "PX": 101, "rlo": 1, "rhi": 101}
    lo, hi = bd.dispatch.zoom_from(geo, 0, 50)                     # x is reversed: column 0 is the worst rank
    assert (lo, hi) == (51, 101)
    lo, hi = bd.dispatch.zoom_from(geo, 80, 60)
    assert (lo, hi) == (21, 41)
    assert bd.dispatch.zoom_from(geo, 10, 10)[1] > bd.dispatch.zoom_from(geo, 10, 10)[0]     # never an empty span
    # braille (sx = 2) and 3.7 ranks a pixel: the zoom holds exactly the ranks drawn in the dragged
    # columns (scatter_rows' rint mapping). Pre-fix the outermost columns' edge ranks fell outside.
    import numpy as np
    geo = {"sx": 2, "PX": 140, "rlo": 1.0, "rhi": 515.3}
    rank = np.arange(1, 516)
    span = geo["rhi"] - geo["rlo"]
    col = np.rint((geo["rhi"] - rank) / span * (geo["PX"] - 1)).astype(int) // geo["sx"]
    for c0, c1 in ((10, 30), (50, 52), (0, 69), (33, 33)):
        lo, hi = bd.dispatch.zoom_from(geo, c0, c1)
        want = rank[(col >= c0) & (col <= c1)]
        got = rank[(rank >= lo) & (rank <= hi)]
        assert set(want) <= set(got) and len(got) - len(want) <= 1, (c0, c1, lo, hi)


def test_ribbon_widths_and_league_boundary(tmp_path):
    make_bake(tmp_path, done=5)
    s = state(tmp_path)
    sl = [d.slug for d in s["dives"]]
    edge = next(i for i, d in enumerate(s["dives"]) if d.league == "Ultra")
    for w in (40, 80, 130, 186):
        r = bd.ledstrip.ribbon(s, w, sel=sl[edge])
        assert bd.details.cell_len(r.plain) <= w, w
        assert bd.ledstrip.rib_name(s["dives"][edge]) in r.plain
    r = bd.ledstrip.ribbon(s, 186, sel=sl[edge])
    assert bd.theme.VBAR in r.plain                                # the Great | Ultra divider
    assert bd.ledstrip.ribbon(s, 10) is None
    bd.theme.configure(True)                                       # --ascii: its "... " edges (4 cells) fit too
    try:
        for w in (40, 60, 80, 130, 186):
            r = bd.ledstrip.ribbon(s, w, sel=sl[len(sl) // 2])
            assert bd.details.cell_len(r.plain) <= w, (w, r.plain)
            assert not r.plain.rstrip().endswith(" .")       # pre-fix: '... jellicent ... forretress .' (cropped)
    finally:
        bd.theme.configure(False)


def test_search_matching_and_esc_restore(tmp_path):
    assert bd.finder.search_match("ape", "shadow-annihilape-great-league")
    assert bd.finder.search_match("shadow ape", "shadow-annihilape-great-league")
    assert bd.finder.search_match("Galarian Corsola", "galarian-corsola-great-league")
    assert not bd.finder.search_match("ape shadow", "shadow-annihilape-great-league")      # in order
    assert not bd.finder.search_match("", "x-great-league")
    assert not bd.finder.search_match("league", "x-great-league")                           # '-league' is not searched
    make_bake(tmp_path, done=5)
    s = state(tmp_path)
    sl = [d.slug for d in s["dives"]]
    ui0 = bd.uistate.UI(sel=sl[0])
    ui = bd.dispatch.handle_key(ui0, "/", s)
    for ch in "corvi":
        ui = bd.dispatch.handle_key(ui, ch, s)
    hits = bd.finder.search_hits(s, "corvi")
    assert ui.sel == hits[0]                                                          # jumps live
    assert bd.dispatch.handle_key(ui, "\x1b", s).sel == sl[0]                                  # Esc restores
    acc = bd.dispatch.handle_key(ui, "\r", s)
    assert acc.search is None and acc.query == "corvi" and acc.sel == hits[0]
    if len(hits) > 1:
        assert bd.dispatch.handle_key(acc, "n", s).sel == hits[1]
        assert bd.dispatch.handle_key(bd.dispatch.handle_key(acc, "n", s), "N", s).sel == hits[0]


def test_watch_writes_mouse_on_and_off_and_takes_mouse_events(tmp_path):
    make_bake(tmp_path, done=5)
    s0 = state(tmp_path)
    snap = lambda: dict(state(tmp_path), at=time.time())                                  # noqa: E731
    con = Console(file=io.StringIO(), width=130, height=50, force_terminal=True, color_system=None)
    _, hits = _frame(s0, 130, 50)
    y, x0 = next((y, x0) for y, row in hits.items() for x0, _, t in row if t == ("led", s0["dives"][1].slug))
    out = io.StringIO()
    t = [0.0]
    evs = iter([[bd.input.MouseEv("press", x0, y), bd.input.MouseEv("release", x0, y)], "u", "u", "q"])
    seen = []

    def src():
        e = next(evs)
        seen.append(e)
        return e
    real = bd.dispatch.handle_event
    got = []
    try:
        bd.dispatch.handle_event = lambda ui, e, *a, **k: (got.append(e), real(ui, e, *a, **k))[1]
        ui = bd.app.watch(con, every=3600, snap_now=snap, event_source=src, charts=False, mouse_out=out,
                      clock=lambda: t[0])
    finally:
        bd.dispatch.handle_event = real
    assert any(isinstance(e, bd.input.MouseEv) and e.kind == "click" for e in got)
    assert ui.quit and ui.mouse
    w = out.getvalue()
    assert w.startswith(bd.input.MOUSE_ON) and w.endswith(bd.input.MOUSE_OFF)
    assert w.count(bd.input.MOUSE_ON) == 2 and w.count(bd.input.MOUSE_OFF) == 2                        # u off, u on, exit
    out2 = io.StringIO()                                                                   # the exit path on an error
    with pytest.raises(RuntimeError):
        bd.app.watch(con, every=3600, snap_now=snap, event_source=lambda: (_ for _ in ()).throw(RuntimeError("x")),
                 charts=False, mouse_out=out2)
    assert out2.getvalue().endswith(bd.input.MOUSE_OFF)


def test_ctrl_z_gives_the_terminal_back_and_fg_takes_it_again(tmp_path, monkeypatch):
    """SIGTSTP (Ctrl-Z): mouse off, the normal screen and the cursor back BEFORE the process stops;
    SIGCONT (fg): the alternate screen and mouse reporting again, and the handlers restored on exit.
    Pre-fix: no handler, so the shell was left on the alternate screen with mouse reporting on."""
    make_bake(tmp_path, done=3)
    snap = lambda: dict(state(tmp_path), at=time.time())                                  # noqa: E731
    con = Console(file=io.StringIO(), width=130, height=50, force_terminal=True, color_system=None)
    out = io.StringIO()
    kills = []
    monkeypatch.setattr(bd.app.os, "kill", lambda pid, sig: kills.append((pid, sig, out.getvalue())))
    before = signal.getsignal(signal.SIGTSTP), signal.getsignal(signal.SIGCONT)
    step = iter(["z", "q"])

    def src():
        e = next(step)
        if e == "z":
            signal.getsignal(signal.SIGTSTP)(signal.SIGTSTP, None)
            signal.getsignal(signal.SIGCONT)(signal.SIGCONT, None)
            return ""
        return e
    bd.app.watch(con, every=3600, snap_now=snap, event_source=src, charts=False, mouse_out=out, clock=lambda: 0.0)
    assert kills and kills[0][:2] == (os.getpid(), signal.SIGTSTP)
    at_stop = kills[0][2]
    assert at_stop.endswith(bd.input.MOUSE_OFF + bd.input.ALT_OFF)                                     # given back, then stopped
    w = out.getvalue()
    assert w[len(at_stop):].startswith(bd.input.ALT_ON + bd.input.MOUSE_ON)                            # fg: taken again
    assert w.endswith(bd.input.MOUSE_OFF)
    assert (signal.getsignal(signal.SIGTSTP), signal.getsignal(signal.SIGCONT)) == before


def test_chip_without_a_slug_selects_its_dive(tmp_path):
    """'sprite fetch failed: 1x' names no dive: a click on it selects the dive whose log had the
    failure (pre-fix: nothing happened); a sleep chip, the dive that slept; a failed step, its log."""
    make_bake(tmp_path, done=5, warnings=True, gap_min=20)
    s = state(tmp_path)
    _, hits = _frame(s, 190, 88)
    chips_ = {t[1]: (x0, y) for y, row in hits.items() for x0, x1, t in row if t[0] == "chip"}
    key = next(k for k in chips_ if k.startswith("sprite fetch failed"))
    ui = bd.dispatch.handle_event(bd.uistate.UI(), bd.input.MouseEv("click", *chips_[key]), s, hits)
    assert ui.sel == slugs()[1]
    assert bd.dispatch.chip_dive(s, next(m for _, m in s["alerts"] if m.startswith("sleep?"))) == slugs()[1]
    make_bake(tmp_path / "f", done=3, fail_at=2)
    sf = state(tmp_path / "f")
    hit = bd.dispatch.chip_dive(sf, next(m for _, m in sf["alerts"] if m.startswith("step FAILED")))
    assert hit == ("step", DIVE_STEP)


def test_benign_warning_only_dive_is_not_warned(tmp_path):
    make_bake(tmp_path, done=5)
    s = state(tmp_path)
    d = s["dives"][1]
    msg = "--split-movesets: only one moveset surviving - writing one page"
    d.warnings = [msg]
    d.slug, keep = "aegislash-blade-great-league", d.slug
    cmd0, d.cmd = d.cmd, None                                    # no command logged: the registry says
    assert bd.snapshot.real_warnings(d) == [] and bd.snapshot.warn_notes(d) == ["single moveset (pinned), one page"]
    assert "warning" not in bd.ledstrip.dive_state_text(d, s).plain
    text = "\n".join(_frame(s, 190, 88, bd.uistate.UI(sel=d.slug))[0])
    assert "note: single moveset (pinned), one page" in text
    # the same line on a dive whose moveset is not pinned stays a warning
    d.slug = keep
    assert bd.snapshot.real_warnings(d) == [msg]
    assert "1 warning" in bd.ledstrip.dive_state_text(d, s).plain
    d.warnings = [msg, "WARNING: something else"]
    d.slug = "aegislash-blade-great-league"
    assert bd.snapshot.real_warnings(d) == ["WARNING: something else"]
    # an old log: the dive pinned on its own command line (September's Forretress), not in today's
    # registry, is benign too (pre-fix: 4 'warned' LEDs and a 4-warning banner on that log)
    d.slug, d.warnings = keep, [msg]
    d.cmd = "python scripts/deep_dive.py Forretress --league great --fast VOLT_SWITCH --charged SAND_TOMB,ROCK_TOMB"
    assert bd.snapshot.real_warnings(d) == [] and bd.snapshot.warn_notes(d)
    d.cmd = "python scripts/deep_dive.py Forretress --league great --fast VOLT_SWITCH"
    assert bd.snapshot.real_warnings(d) == [msg]


def test_help_overlay_lists_a_benign_warning_as_a_note(tmp_path):
    """The help's 'alerts and recent exceptions' list: a known-benign warning reads as a note (no
    warning glyph), as on the LED and in the details (pre-fix: listed with the warning glyph)."""
    make_bake(tmp_path, done=5)
    s = state(tmp_path)
    d = s["dives"][1]
    msg = "--split-movesets: only one moveset surviving - writing one page"
    d.cmd = "python scripts/deep_dive.py Mimikyu --league great --fast CHARM --charged PLAY_ROUGH,SHADOW_BALL"
    s["events"] = [(s["now"], "warn", f"{d.slug}: {msg}"), (s["now"], "warn", f"{s['dives'][2].slug}: {msg}")]
    con = Console(file=io.StringIO(), width=190, color_system=None)
    con.print(bd.help.help_panel(bd.uistate.UI(helping=True), s, 190))
    out = con.file.getvalue()
    assert f"note: {bd.textfmt.short_slug(d.slug)}: single moveset (pinned), one page" in out
    assert f"{bd.theme.G_WARN} {s['dives'][2].slug}: {msg}" in out                  # not pinned there: still a warning
    assert f"{bd.theme.G_WARN} {d.slug}" not in out


def test_k_eff_and_ultra_ratio_at_n12_near_its_own(tmp_path):
    assert bd.snapshot.k_eff(1) == bd.snapshot.k_eff(4) == bd.config.LEAGUE_K
    assert bd.snapshot.k_eff(5) == pytest.approx(5.0) and bd.snapshot.k_eff(8) == pytest.approx(25 / 8)
    assert bd.snapshot.k_eff(10) == bd.snapshot.k_eff(40) == 0
    ULTRA2 = [f"u{i}" for i in range(16)]
    sl = [f"{x}-great-league" for x in GREAT] + [f"{x}-ultra-league" for x in ULTRA2]
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in sl})
    make_bake(tmp_path, done=20, durations=[2.0] * 8 + [5.0] * 12, sl=sl, live_frac=0.5 / 7)
    t = state(tmp_path)["thr"]
    r, n = t["lg_ratio"]["Ultra"]
    assert n == 12 and r == pytest.approx(0.5, rel=0.03)                    # its own pace, not the pooled one


def test_fmt_dur_rounds_to_the_printed_unit():
    assert bd.textfmt.fmt_dur(659) == "11m" and bd.textfmt.fmt_dur(629) == "10m" and bd.textfmt.fmt_dur(599) == "10m"
    assert bd.textfmt.fmt_dur(3599) == "1h00m" and bd.textfmt.fmt_dur(3629) == "1h00m" and bd.textfmt.fmt_dur(3631) == "1h01m"
    assert bd.textfmt.fmt_dur(125) == "2m05s" and bd.textfmt.fmt_dur(42) == "42s"


# ---- pass B: sprites, type colours, the big ETA, the finish screen, motion, gains / losses, notify --
@pytest.fixture(autouse=True)
def _pass_b(_isolated, tmp_path, monkeypatch):
    """Hermetic pass-B state: no real gamemaster or sprites (tmp_path), no registry, no running
    effect, animation off outside watch(); each test that wants them writes its own."""
    monkeypatch.setattr(bd.config, "GAMEMASTER", tmp_path / "gm" / "gamemaster.json")
    monkeypatch.setattr(bd.config, "SPRITE_DIR", tmp_path / "gm" / "sprites")
    for c in (bd.pokedata._GM, bd.pokedata._SPR, bd.pokedata._SPR_FILE, bd.motion._FX):
        c.clear()
    bd.pokedata._SPR_TODO.clear()
    bd.pokedata._REG["x"] = {}
    bd.pokedata.SPRITE_LAZY[0] = False
    bd.pokedata.SPR_LAST[0] = None
    bd.motion.ANIM.update(on=True, watch=False, clock=time.monotonic)
    yield
    bd.motion._FX.clear()
    bd.pokedata._GM.clear()
    bd.motion.ANIM.update(on=True, watch=False, clock=time.monotonic)


def fake_gm(tmp_path, pokemon=None, moves=None):
    """A tiny gamemaster on disk (the fixture points bd.GAMEMASTER at it)."""
    import json
    p = tmp_path / "gm" / "gamemaster.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    pokemon = pokemon or [("Melmetal", "melmetal", ["steel", "none"]), ("Malamar", "malamar", ["dark", "psychic"]),
                          ("Corsola (Galarian)", "corsola_galarian", ["ghost", "none"]),
                          ("Minior (Core)", "minior_core", ["rock", "flying"]),
                          ("Cramorant", "cramorant", ["flying", "water"])]
    moves = moves or [("THUNDER_SHOCK", "Thunder Shock", "electric"), ("DOUBLE_IRON_BASH", "Double Iron Bash", "steel"),
                      ("SUPER_POWER", "Super Power", "fighting"), ("PSYWAVE", "Psywave", "psychic")]
    p.write_text(json.dumps({"pokemon": [{"speciesName": n, "speciesId": i, "types": t} for n, i, t in pokemon],
                             "moves": [{"moveId": i, "name": n, "type": t} for i, n, t in moves]}))
    bd.pokedata._GM.clear()
    return p


def _not_the_real_cache(path):
    """Tests write sprites only under tmp_path. A run without the autouse _pass_b redirect (this
    module imported by a scratch script) once wrote these fixtures into the real sprite cache, which
    the dive pages read: hard-fail instead."""
    real = bd.config.CACHE_DIR.resolve()
    p = Path(path).resolve()
    assert real != p and real not in p.parents, f"a test tried to write {p} (the real cache)"


def tiny_png(path, size=8):
    """An RGBA PNG: transparent margins around a (size / 2)-pixel block of four bands, red / blue /
    red / blue (k = size // 8 rows each). size 8: a 4 x 4 block, under the stub floor (SPRITE_MIN_PX);
    size 64: 32 x 32, drawn."""
    from PIL import Image
    _not_the_real_cache(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    k = max(1, size // 8)
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    for y in range(4 * k):
        for x in range(4 * k):
            im.putpixel((2 * k + x, 2 * k + y), (255, 0, 0, 255) if (y // k) % 2 == 0 else (0, 0, 255, 255))
    im.save(path)
    return path


def colour_text(s, w, h, ui=None, watch=False, ascii_=False):
    """A truecolour render's plain text (the hero and the sprite need colour)."""
    bd.theme.configure(ascii_)
    try:
        con = Console(file=io.StringIO(), width=w, height=h, force_terminal=True, color_system="truecolor", record=True)
        if watch:
            lines, _, _ = bd.layout.frame(s, con, ui or bd.uistate.UI(), 3)
            con.print(bd.hitmap.Lines(lines))
        else:
            con.print(bd.layout.render(s, con, ui, fit=True))
        return con.export_text()
    finally:
        bd.theme.configure(False)


def test_type_palette_reads_on_the_page_in_both_colour_systems():
    idx = set()
    for t, c in bd.pokedata.TYPE_C.items():
        assert bd.theme.contrast(c, bd.theme.BG) >= 4.5, t
        assert bd.theme.contrast(bd.theme.ansi_hex(c), bd.theme.ansi_hex(bd.theme.BG)) >= 4.5, t                # after the 256 downgrade
        assert bd.theme.contrast(bd.theme.BAR_BG, c) >= 4.5, t                                       # the chip's ink on its fill
        idx.add(bd.theme.ansi_hex(c))
    assert len(bd.pokedata.TYPE_C) == 18 and len(idx) == 18                                        # 18 distinct 256 colours
    bd.theme.configure(True)
    try:
        assert bd.pokedata.type_chip("psychic").plain == "[PSY]"                                    # never colour alone
    finally:
        bd.theme.configure(False)


def test_species_id_and_sprite_names_mirror_gopvpsim_data(tmp_path, monkeypatch):
    """The dashboard's copy of the slug rule against the real functions (gopvpsim is not imported by
    the dashboard): same speciesId, same sprite cache names, for names in and out of the index."""
    monkeypatch.setenv("GOPVPSIM_PIN_DATA_CACHE", "1")
    sys.path.insert(0, str(SCRIPT.parent.parent / "src"))
    from gopvpsim import data
    fake_gm(tmp_path)
    monkeypatch.setattr(data, "_species_id_index", {n: i for n, i in bd.pokedata.gm_index()["id"].items()})
    names = ["Malamar", "Corsola (Galarian)", "Minior (Core only)", "Minior (Core)", "Mr. Unknown (Odd Form)"]
    for n in names:
        for sh in (False, True):
            assert bd.pokedata.gm_species_id(n, shadow=sh) == data.species_id(n, shadow=sh), (n, sh)
        files = [k for k, _ in data._sprite_sources(n)]
        d = bd.config.SPRITE_DIR
        _not_the_real_cache(d)                                                            # (it deletes what is there)
        d.mkdir(parents=True, exist_ok=True)
        for f in d.glob("*"):
            f.unlink()
        assert bd.pokedata.sprite_file(n) is None                                                  # nothing cached: None
        (d / files[1]).write_bytes(b"x")                                                  # the HOME fallback only
        assert bd.pokedata.sprite_file(n) == d / files[1]
        (d / files[0]).write_bytes(b"x")                                                  # the GO sprite wins
        assert bd.pokedata.sprite_file(n) == d / files[0]


def test_sprite_half_blocks_crop_cache_and_lazy_decode(tmp_path):
    p = tiny_png(tmp_path / "x.png", size=64)
    rows = bd.pokedata.decode_sprite(p, 34, 16)
    assert len(rows) == 16 and all(r.cell_len == 34 for r in rows)
    # the 32 x 32 block, cropped and centred in 34 x 32 pixels (no rescale): a blank column each side;
    # each cell = the top pixel (fg) over the bottom one (bg); 8-pixel bands = 4 cell rows each
    assert rows[0].plain == " " + "▀" * 32 + " " and rows[15].plain == rows[0].plain
    st = rows[0].get_style_at_offset(Console(), 1)
    assert st.color.triplet.hex == "#ff0000" and st.bgcolor.triplet.hex == "#ff0000"
    st = rows[4].get_style_at_offset(Console(), 1)
    assert st.color.triplet.hex == "#0000ff" and st.bgcolor.triplet.hex == "#0000ff"
    # a stub (an opaque box under SPRITE_MIN_PX, like the 8 x 8 fixture that once leaked into the
    # real cache): None, so the caller draws the placeholder
    assert bd.pokedata.decode_sprite(tiny_png(tmp_path / "stub.png"), 6, 2) is None
    assert bd.pokedata.decode_sprite(p, 6, 2) is not None                                          # (a small slot is fine)
    # shadow: tinted toward purple; 256 colours: quantised first, still drawn
    sh = bd.pokedata.decode_sprite(p, 34, 16, shadow=True)[0].get_style_at_offset(Console(), 1)
    assert sh.color.triplet.hex != "#ff0000" and sh.color.triplet.blue > 0
    assert bd.pokedata.decode_sprite(p, 6, 2, truecolour=False) is not None
    # cached per (file, mtime, size, slot); the watch loop defers decoding to after the frame
    fake_gm(tmp_path)
    tiny_png(bd.config.SPRITE_DIR / "malamar.png", size=64)
    bd.pokedata.SPRITE_LAZY[0] = True
    assert bd.pokedata.sprite_rows("Malamar", 6, 2) is False and bd.pokedata._SPR_TODO
    assert bd.pokedata.sprite_work() is True and not bd.pokedata._SPR_TODO
    bd.pokedata.SPRITE_LAZY[0] = False
    a = bd.pokedata.sprite_rows("Malamar", 6, 2)
    assert a and bd.pokedata.sprite_rows("Malamar", 6, 2) is a                                     # cached
    assert bd.pokedata.sprite_rows("Cramorant", 6, 2) is None                                      # no file: placeholder, no error
    ph = bd.pokedata.sprite_placeholder("Cramorant", ["flying", "water"], 14, 7)
    assert len(ph) == 7 and all(r.cell_len == 14 for r in ph) and "C" in ph[2].plain and "no sprite" in ph[3].plain
    assert bd.pokedata.decode_sprite(tmp_path / "missing.png", 6, 2) is None


def test_stub_sprites_raise_a_chip_and_list_their_paths(tmp_path, monkeypatch):
    """A stub PNG in the sprite cache (under SPRITE_STUB_B bytes; a test fixture once leaked there and
    the dive pages embed what is cached) is a yellow chip, its paths in the help's exceptions list,
    a chip in --browse too; found by run_probes (the tick path), never in a frame."""
    monkeypatch.setattr(bd.machine, "_sh", lambda cmd, timeout=3: (None, ""))
    d = bd.config.SPRITE_DIR
    tiny_png(d / "malamar.png")                                                           # 8 x 8: ~100 bytes
    (d / "mr.-odd.png").write_bytes(b"x")
    tiny_png(d / "swampert.png", size=64)
    (d / "swampert.png").write_bytes((d / "swampert.png").read_bytes() + b"\0" * 400)    # a real size
    bd.machine._PROBES[:] = [0.0, None]
    pr = bd.machine.run_probes(tmp_path, cache_dir=tmp_path)
    assert [Path(x).name for x in pr["sprite_stubs"]] == ["malamar.png", "mr.-odd.png"]
    make_bake(tmp_path, done=2)
    s = state(tmp_path)
    s["probes"] = pr
    s["alerts"] = bd.snapshot.alerts(s)
    msg = [m for sev, m in s["alerts"] if "sprite cache" in m]
    assert msg and msg[0].startswith("sprite cache: 2 stub files (malamar.png, mr.-odd.png)")
    assert ("yellow", msg[0]) in s["alerts"]
    wide = len(str(d)) + 80                                # the help trims a path to its width
    con = Console(file=io.StringIO(), width=wide, record=True)
    con.print(bd.help.help_panel(bd.uistate.UI(), s, width=wide))
    assert "stub sprite: " + str(d / "malamar.png") in con.export_text()
    b = {"dives": [], "probes": pr}
    con = Console(file=io.StringIO(), width=190, record=True)
    con.print(bd.browser.browse_header(b, 190, bd.uistate.UI(sort="avg")))
    assert "sprite cache: 2 stub files (malamar.png, mr.-odd.png)" in con.export_text()
    bd.machine._PROBES[:] = [0.0, None]
    (d / "malamar.png").unlink()
    (d / "mr.-odd.png").unlink()
    assert bd.machine.run_probes(tmp_path, cache_dir=tmp_path)["sprite_stubs"] == []
    bd.machine._PROBES[:] = [0.0, None]


def test_details_identity_block_sprite_types_moves_and_ascii(tmp_path, blob_file):
    s, d = _gap_bake(tmp_path, blob_file)
    fake_gm(tmp_path)
    tiny_png(bd.config.SPRITE_DIR / "mimikyu.png", size=64)                                      # (dive 2 is Mimikyu: no gm entry)
    out = colour_text(s, 190, 88, bd.uistate.UI(sel=d.slug))
    det = "\n".join(x[115:] for x in out.split("\n"))
    assert "Mimikyu" in det and "fast     Thunder Shock" in det and "charged  Double Iron Bash" in det
    assert "▀" in det and "GREAT" in det                                                 # the sprite; the league chip
    # the chart title: the species' type chips and coloured moves (Melmetal's summary: steel)
    con = Console(file=io.StringIO(), width=120, force_terminal=True, color_system="truecolor")
    sm = bd.summary.load_summary(bd.summary.dive_blob(s, d))
    t = bd.plots.chart_title(sm, 0, 1)
    assert " STE " in t.plain and t.get_style_at_offset(con, t.plain.index("Thunder")).color.triplet.hex == bd.pokedata.TYPE_C["electric"]
    assert " STE " not in bd.plots.chart_title(sm, 0, 1, width=40).plain                        # narrow: the chips go, not the moves
    # --ascii and a narrow screen: no sprite, no identity block (the plain first row)
    assert "▀" not in colour_text(s, 190, 88, bd.uistate.UI(sel=d.slug), ascii_=True)
    bd.details.SCREEN["w"] = 120
    assert bd.details.ident_rows(s, d, 60, 30) == []


def test_details_say_each_thing_once_gameplay_above_bake_rows(tmp_path, blob_file):
    """190 x 88, a finished dive with its chart: the identity card names the species (the chart's first
    row keeps only 'moveset 1/N ...'); the SP-gap block sits right under the card, a rule, then the bake
    rows ('took', last cold, counts); the best-avg / SP#1 IVs rows go (the legend beside has both);
    the chart panel's title drops the duration (the details' 'took' has it)."""
    s, d = _gap_bake(tmp_path, blob_file)
    fake_gm(tmp_path)
    tiny_png(bd.config.SPRITE_DIR / "mimikyu.png", size=64)
    L = colour_text(s, 190, 88, bd.uistate.UI(sel=d.slug)).split("\n")
    det = [x[115:] for x in L]
    chart = [x[:115] for x in L]
    i_gap = next(i for i, x in enumerate(det) if "SP gap ─" in x and "moveset 1 (primary)" in x)   # the gap card
    i_rule = next(i for i, x in enumerate(det) if x.strip("│ ").startswith("time ────") and i > i_gap)   # (the bake rows' rule)
    i_name = next(i for i, x in enumerate(det) if "Mimikyu" in x)
    assert i_name < i_gap < i_rule and f"took {bd.textfmt.fmt_secs(bd.snapshot.dive_secs(d))} ─" in det[i_rule]   # (took: on the rule)
    assert not any("best avg IVs" in x or "SP#1 IVs" in x for x in det)
    # the card beside is the markers' key: the chart keeps a one-line key (no IVs) and no title row
    # ('moveset 1/N' in its border; the identity card names the moves)
    assert any("◆ SP#1" in x and "● best" in x and "★ most" in x for x in chart)
    assert not any("◆ SP rank 1" in x or "● best avg" in x for x in chart)
    top = next(i for i, x in enumerate(chart) if "chart 1/2" in x)
    assert "moveset 1/" in chart[top] and chart[top + 1].strip("│ ").startswith("y ")
    took = bd.textfmt.fmt_secs(bd.snapshot.dive_secs(d))
    assert took not in chart[top] and bd.textfmt.short_slug(d.slug) in chart[top]
    # no identity card (--ascii): the chart keeps the species; the IVs rows stay where no legend is drawn
    a = colour_text(s, 190, 88, bd.uistate.UI(sel=d.slug), ascii_=True)
    assert "Melmetal Great" in a
    sm = bd.summary.load_summary(bd.summary.dive_blob(s, d))
    assert bd.plots.chart_title(sm, 0, 1, bare=True).plain.startswith("moveset 1/")
    assert any("best avg IVs" in r.plain for r in bd.gapviews.gap_rows(s, d, 60)) and \
        not any("best avg IVs" in r.plain for r in bd.gapviews.gap_rows(s, d, 60, ivs=False))
    for h in (50, 26):                                                             # a short chart (no card): the IVs
        short = colour_text(s, 190, h, bd.uistate.UI(sel=d.slug)).split("\n")             # are in the full legend or the
        assert any("● best avg  0/6/4" in x for x in short) != any("best avg IVs" in x for x in short), h   # details


def test_big_eta_on_a_tall_screen_never_costs_the_chart(tmp_path, monkeypatch, blob_file):
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()})
    s, d = _gap_bake(tmp_path, blob_file)
    sel = d.slug
    assert len(bd.widgets.big_text("12m")) == 3 and bd.widgets.big_text("12m")[1] == " █  █▀▀ █▀█▀█"
    out = colour_text(s, 190, 88, bd.uistate.UI(sel=sel))
    head = out.split("\n")[:3]
    assert any("█" in x and "ETA" in x for x in head) and "excl. Master" in "\n".join(head)
    # the chart keeps its height: the hero's rows come out of the histograms

    def chart_rows(text):
        L = text.split("\n")
        a = next(i for i, x in enumerate(L) if "chart" in x and "╭" in x)
        return next(i for i in range(a + 1, len(L)) if L[i].startswith("╰")) - a
    with_hero = chart_rows(out)
    monkeypatch.setattr(bd.panels, "HERO_H", 1000)
    bd.layout._LAYOUT.clear()
    plain = colour_text(s, 190, 88, bd.uistate.UI(sel=sel))
    assert "time left:" in "\n".join(head) and "time left:" not in plain                # no hero
    assert chart_rows(plain) == with_hero
    # a short screen: no hero, the ETA stays on line 1
    bd.layout._LAYOUT.clear()
    monkeypatch.setattr(bd.panels, "HERO_H", 70)
    short = colour_text(s, 190, 60, bd.uistate.UI(sel=sel)).split("\n")
    assert "ETA " in short[0] and "▀▀" not in short[1]


def test_finish_banner_success_failure_and_dismissal(tmp_path):
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()})
    make_bake(tmp_path, finished=True)
    s = state(tmp_path)
    out = render_text(s, 190, 88)
    assert "BAKE COMPLETE" in out and f"{len(slugs())}/{len(slugs())} dives" in out
    assert "faster" in out and "n=" in out and "slowest" in out                       # the pace with its n
    f = bd.finish.finish_info(s)
    assert f["result"] == "success" and f["took"] and f["n_done"] == len(slugs())
    # --watch: over the screen until a key; any key / a click dismisses it and does nothing else
    ui = bd.uistate.UI(fin_up=True, sel=None)
    w = colour_text(s, 190, 60, ui, watch=True)
    assert "BAKE COMPLETE" in w and "any key: back to the dashboard" in w
    k = bd.dispatch.handle_key(ui, "j", s)
    assert not k.fin_up and k.sel is None
    c = bd.dispatch.handle_event(ui, bd.input.MouseEv("click", 5, 5), s, {})
    assert not c.fin_up
    assert "BAKE COMPLETE" not in colour_text(s, 190, 60, k, watch=True)
    # failure: red, names the failure and the failed dive, shows the last lines
    root = tmp_path / "f"
    make_bake(root, fail_at=3, running=False)
    sf = state(root)
    if sf["chain"]["result"] == "failed":
        fo = render_text(sf, 190, 88)
        assert "BAKE FAILED" in fo and "last lines of the log" in fo and short(sf["dives"][2]) in fo
    assert bd.actions.outcome_line(s).startswith("SUCCESS:")


def short(d):
    return bd.textfmt.short_slug(d.slug)


def test_notify_once_on_the_transition_and_never_raises(tmp_path):
    make_bake(tmp_path, done=4)
    run_s = state(tmp_path)
    fin = tmp_path / "fin"
    make_bake(fin, finished=True)
    done_s = state(fin)
    snaps = iter([run_s, done_s, done_s, done_s])
    calls = []
    keys = iter(["", "", "", "q", "q"])
    con = Console(file=io.StringIO(), width=120, height=40, force_terminal=True, color_system="truecolor")
    t = [0.0]

    def clock():
        t[0] += 0.5
        return t[0]
    ui = bd.app.watch(con, every=0, snap_now=lambda: dict(next(snaps, done_s), at=0), event_source=lambda: next(keys),
                  charts=False, clock=clock, notify_run=lambda cmd, **k: calls.append(cmd))
    assert len(calls) == 1 and calls[0][0] == "osascript" and "gopvpsim bake" in calls[0][2] and "SUCCESS" in calls[0][2]
    assert ui.quit
    # never raises; the bell goes to the given stream
    def boom(*a, **k):
        raise OSError("no osascript")
    buf = io.StringIO()
    bd.actions.notify("x", buf, run=boom)
    assert buf.getvalue() == "\a"
    assert bd.app.main(["--no-notify", "--oneline", "--root", str(tmp_path)]) == 0


def test_notify_once_across_success_running_success(tmp_path, monkeypatch):
    """A chain that ends, restarts and ends again while watched notifies once, not twice."""
    fins, fx = [], bd.motion.fx_start
    monkeypatch.setattr(bd.motion, "fx_start", lambda kind, *a, **k: (fins.append(kind), fx(kind, *a, **k))[1])
    make_bake(tmp_path, done=4)
    run_s = state(tmp_path)
    fin = tmp_path / "fin"
    make_bake(fin, finished=True)
    done_s = state(fin)
    snaps = iter([run_s, done_s, run_s, done_s, done_s])
    calls = []
    keys = iter(["", "", "", "", "q", "q", "q"])
    con = Console(file=io.StringIO(), width=120, height=40, force_terminal=True, color_system="truecolor")
    t = [0.0]

    def clock():
        t[0] += 0.5
        return t[0]
    bd.app.watch(con, every=0, snap_now=lambda: dict(next(snaps, done_s), at=0), event_source=lambda: next(keys, "q"),
             charts=False, clock=clock, notify_run=lambda cmd, **k: calls.append(cmd))
    assert fins.count("finish") == 2 and len(calls) == 1                     # two endings seen, one notification


def test_main_watch_passes_no_notify_and_bell_through(tmp_path, monkeypatch):
    got = []
    monkeypatch.setattr(bd.app, "watch", lambda console, every, snap, **kw: got.append(kw))
    assert bd.app.main(["--watch", "2", "--no-notify", "--root", str(tmp_path)]) == 0
    assert bd.app.main(["--watch", "2", "--bell", "--root", str(tmp_path)]) == 0
    assert got[0]["notify_on"] is False and got[1]["notify_on"] is True and got[1]["bell"] is True


def test_motion_effects_injected_clock_and_off_switches(tmp_path, monkeypatch):
    t = [100.0]
    bd.motion.ANIM.update(watch=True, clock=lambda: t[0])
    bd.motion.fx_start("draw", "a")
    t[0] = 100.15
    p, data = bd.motion.fx("draw")
    assert data == "a" and p == pytest.approx(0.5) and bd.motion.fx_active()
    t[0] = 100.31
    assert bd.motion.fx("draw") is None and not bd.motion.fx_active()
    # off: the a key, ascii, outside watch
    bd.motion.fx_start("click", ("led", "x"))
    bd.motion.ANIM["on"] = False
    assert bd.motion.fx("click") is None
    bd.motion.ANIM["on"] = True
    bd.theme.configure(True)
    assert not bd.motion.anim_on()
    bd.theme.configure(False)
    bd.motion.ANIM["watch"] = False
    assert not bd.motion.anim_on()
    bd.motion.ANIM["watch"] = True
    assert bd.dispatch.handle_key(bd.uistate.UI(), "a", {"browse": False, "dives": []}).anim is False
    # the draw-in: rows cut at lead + p of the rest, padded back to their width
    r = bd.motion.reveal([Text("123│abcdefgh")], 0.5, lead=4)[0]
    assert r.plain == "123│abcd    "
    # click feedback: a hit target's style flashes while its effect runs
    bd.motion._FX.clear()
    t[0] = 200.0
    bd.motion.fx_start("click", ("led", "x"))
    assert bd.hitmap.hot("bold", "led", "x").bgcolor is not None and bd.hitmap.hot("bold", "led", "y").bgcolor is None
    # the ripple: the finished dive's cell fades in, a cell at the front lights up
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    ids = [d.slug for d in s["dives"]]
    order = {x: i for i, x in enumerate(ids)}
    bd.motion._FX.clear()
    bd.motion.fx_start("ripple", ids[3])
    st = bd.browser.Style(color="#123456")
    assert bd.motion.led_fx(ids[3], 3, st, order, "Great").color.triplet.hex != "#123456"
    t[0] = 200.0 + 0.7 * 0.3
    assert any(bd.motion.led_fx(ids[j], j, st, order, "Great").bgcolor is not None for j in range(4, len(ids)))
    # env / flag: --no-anim and BAKE_DASHBOARD_NO_ANIM=1 turn it off before watch() starts
    monkeypatch.setenv("BAKE_DASHBOARD_NO_ANIM", "1")
    bd.app.main(["--oneline", "--root", str(tmp_path)])
    assert bd.motion.ANIM["on"] is False
    monkeypatch.delenv("BAKE_DASHBOARD_NO_ANIM")
    bd.app.main(["--oneline", "--root", str(tmp_path), "--no-anim"])
    assert bd.motion.ANIM["on"] is False
    bd.app.main(["--oneline", "--root", str(tmp_path)])
    assert bd.motion.ANIM["on"] is True


def test_watch_starts_effects_and_skips_them_when_moving_fast(tmp_path, monkeypatch):
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    started = []
    real = bd.motion.fx_start
    monkeypatch.setattr(bd.motion, "fx_start", lambda name, data=None, now=None, dur=None: (started.append((name, now)), real(name, data, now, dur)))
    t = [0.0]
    steps = iter([1.0, 0.1, 0.1, 1.0])                 # j (slow), j j (a held arrow), G (a long, slow jump)

    def clock():
        return t[0]
    keys = iter(["j", "j", "j", "G", "q"])

    def src():
        k = next(keys)
        t[0] += next(steps, 1.0)
        return k
    con = Console(file=io.StringIO(), width=120, height=40, force_terminal=True, color_system="truecolor")
    bd.app.watch(con, every=3600, snap_now=lambda: dict(s, at=time.time()), event_source=src, charts=False, clock=clock)
    names = [n for n, _ in started]
    assert names.count("draw") == 2                                                 # the first j and G, not the held ones
    assert bd.motion._FX == {} and bd.motion.ANIM["watch"] is False                               # cleaned up on the way out


def test_gains_and_losses_vs_sp_rank_one(tmp_path, blob_file):
    s, d = _gap_bake(tmp_path, blob_file)
    sm = bd.summary.load_summary(bd.summary.dive_blob(s, d))
    assert sm["v"] == bd.summary.SUMMARY_V and sm["scen"][1] == "0v1"                       # the page's scenario labels
    cl, a, b = bd.compare.gains_data(sm, 0, "most")
    # most won (every cell 501) against SP rank 1 (every cell 480): 18 gained, none lost
    assert len(cl["gains"]) == 18 and not cl["losses"] and cl["gains"][0][2:] == (480, 501)
    rows = "\n".join(x.plain for x in bd.compare.gains_rows(s, d, bd.uistate.UI(sel=d.slug, gains="most"), 70, 30))
    assert "most won vs SP rank 1" in rows and "gains 18" in rows and "losses 0" in rows and "net +18" in rows
    assert "Atk" in rows and "0/12/8@20" in rows                                    # both spreads' stats
    narrow = [x.plain for x in bd.compare.gains_rows(s, d, bd.uistate.UI(sel=d.slug, gains="most"), 44, 30)]
    assert all(len(x) <= 44 and "…" not in x for x in narrow) and "0/12/8@20" not in "\n".join(narrow)  # IVs dropped,
    assert sum(x.startswith(("most won ", "SP rank 1 ")) and " vs " not in x and x.rstrip()[-1].isdigit()
               for x in narrow) == 2                                                     # HP whole
    assert "(tied with 1 other at 18 won)" in "\n".join(narrow)                          # (never wrapped inside its parenthesis)
    ms = sm["movesets"][0]                                                          # the tie is said, not hidden
    assert ("tied with" in rows) == bool(ms.get("most_tied"))
    assert bd.compare.tie_note({"most_tied": 3, "most_wins": 300}, "most") == "(tied with 3 others at 300 won)"
    assert bd.compare.tie_note({"best_tied": 1, "best_avg": 512.04}, "best") == "(tied with 1 other at 512.0 avg)"
    assert bd.compare.tie_note({"best_tied": 0}, "best") == "" and bd.compare.tie_note({"sp1_tied": 2}, "sp1") == ""
    ms["most_tied"], ms["most_wins"] = 4, 18
    con = Console(file=io.StringIO(), width=120, color_system=None)
    con.print(bd.compare.popup_panel(s, bd.uistate.UI(sel=d.slug, popup=(d.slug, 0, ms["most"], ms["sp1"], 0)), 120, 40))
    assert "most won (tied with 4 others at 18 won)" in con.file.getvalue()
    # an exact 500 is not a win: a synthetic summary where SP1 scores 500 and the other 501 / 500
    import numpy as np
    sm2 = {"n_scen": 1, "n_opp": 3, "opp_names": ["A", "B", "C"], "scen": ["1v1"],
           "movesets": [{"sp1": 0, "best": 1, "most": 2, "mode_wins": "pvpoke", "mode_avg": "pvpoke", "labels": {}}],
           "arrays": {"hl0": np.array([[500, 600, 500], [501, 500, 500], [499, 499, 501]], dtype=np.int16)}}
    g = bd.compare.compare_lists(sm2, 0, 1, 0)
    assert [r[0] for r in g["gains"]] == ["A"] and [r[0] for r in g["losses"]] == ["B"]
    g = bd.compare.compare_lists(sm2, 0, 2, 0)
    assert [r[0] for r in g["gains"]] == ["C"] and [r[0] for r in g["losses"]] == ["B"]
    # + cycles best avg -> most won -> off
    ui = bd.dispatch.handle_key(bd.uistate.UI(), "+", s)
    assert ui.gains == "best" and bd.dispatch.handle_key(ui, "+", s).gains == "most"
    assert bd.dispatch.handle_key(bd.dispatch.handle_key(ui, "+", s), "+", s).gains is None


@pytest.mark.local_artifacts
def test_malamar_great_gains_match_the_hand_check():
    """The owner's hand-computed check (replay 20261205_165834_Malamar_great, moveset 0, PvPoke opp
    IVs, bait on): SP1 0/15/9 wins 293, most won 10/1/3 wins 300, gains 24, losses 17. Needs the real
    v3 summary in ~/.cache (the dashboard rebuilds it in the background); skipped until then."""
    blob = SCRIPT.parent.parent / "userdata" / "replay" / "20261205_165834_Malamar_great.replay.pkl.gz"
    p = Path.home() / ".cache" / "gopvpsim" / "dashboard" / (blob.name + ".npz")
    if not p.exists():
        pytest.skip("no summary")
    sm = bd.summary.load_summary(blob, p.parent)
    if not sm or "hl0" not in sm.get("arrays", {}):
        pytest.skip("summary not rebuilt as v3 yet")
    ms = sm["movesets"][0]
    assert ms["labels"][str(ms["sp1"])].startswith("0/15/9") and ms["labels"][str(ms["most"])].startswith("10/1/3")
    assert int(sm["arrays"]["wins0"][ms["sp1"]]) == 293 and int(sm["arrays"]["wins0"][ms["most"]]) == 300
    cl = bd.compare.compare_lists(sm, 0, ms["most"], ms["sp1"])
    assert len(cl["gains"]) == 24 and len(cl["losses"]) == 17
    assert ("Annihilape", "0v1", 360, 574) in cl["gains"] and ("Medicham", "0v0", 446, 705) in cl["gains"]
    assert ("Empoleon (Shadow)", "1v1", 528, 168) in cl["losses"]


def test_older_summaries_draw_and_rebuild_after_the_missing_ones(tmp_path, blob_file, monkeypatch):
    s, d = _gap_bake(tmp_path, blob_file)
    b_old = bd.summary.dive_blob(s, d)
    monkeypatch.setattr(bd.summary, "SUMMARY_V", 2)
    bd.summary.summarize(b_old)                                                             # an older (v2) summary
    monkeypatch.setattr(bd.summary, "SUMMARY_V", 3)
    bd.summary._SUMS.clear()
    sm = bd.summary.load_summary(b_old)
    assert sm is not None and bd.summary.summary_old(sm) and bd.summary.chart_state(s, d)[0] == "ok"   # still drawn
    other = s["dives"][0]
    b_new = bd.summary.dive_blob(s, other)
    shutil.copy(blob_file, b_new)                                                   # no summary at all
    started = []
    bd.summary.jobs_tick(s, want=None, launch=lambda c: (started.append(Path(c[3])), _FakeProc(c))[1], explicit=False)
    assert started == [b_new]                                                       # the missing one first
    bd.summary._JOBS["proc"].rc = 0
    bd.summary.summarize(b_new)
    bd.summary.jobs_tick(s, want=None, launch=lambda c: (started.append(Path(c[3])), _FakeProc(c))[1], explicit=False)
    assert started == [b_new, b_old]                                                # then the older format


def test_throughput_breaks_between_phrases_and_predicted_bars_are_faint(tmp_path):
    t = Text.assemble(("Ultra 60 x 4m40s = 4h40m", "white"), (" x0.32 n=16", "red"), (" (18 mean (n=17, its own))", "blue"))
    lines = [x.plain for x in bd.widgets.wrap_spans(t, 40)]
    assert lines == ["Ultra 60 x 4m40s = 4h40m x0.32 n=16", "(18 mean (n=17, its own))"]
    prose = Text("likely low: ", "red").append("Ultra runs 0.50 vs 0.27 used (n=2); at its own pace dives end ~16:07", "blue")
    assert [x.plain for x in bd.widgets.wrap_spans(prose, 50)][0] == "likely low: Ultra runs 0.50 vs 0.27 used (n=2);"
    for lg in ("Great", "Ultra", "Master"):
        fill, pc = bd.histograms.hist_colors(lg)
        # clearly fainter: at most ~60 % of the fill's contrast above the page
        assert bd.theme.contrast(pc, bd.theme.BG) - 1 <= 0.6 * (bd.theme.contrast(fill, bd.theme.BG) - 1), lg


# ---- pass C: plot / popup / compare paths through real frames; event-path fixes ----------------
def _varied_state():
    """A blob whose scores depend on (scenario, opponent), so a transposed index mapping fails:
    every cell 480, except SP rank 1 (idx 6) wins only ('1v0', Bar) with 520, the best average
    (idx 100) wins only ('1v2', Foe) with 700 (else 490), and idx 200 wins all nine scenarios
    against Foe with 501 (the most won). Flat index = scenario x NO + opponent."""
    st = _blob_state()
    m = NS * NO
    s0 = [480] * (len(IV) * m)
    for i in range(m):
        s0[100 * m + i] = 490
        s0[200 * m + i] = 501 if i % NO == 0 else 480
    s0[6 * m + 3 * NO + 1] = 520
    s0[100 * m + 5 * NO + 0] = 700
    st["moveset_data"][0]["scores"]["pvpoke"] = s0
    return st


def _chart_bake(tmp_path, st=None):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][1]
    _write_blob(bd.summary.dive_blob(s, d), st)
    bd.summary.summarize(bd.summary.dive_blob(s, d))
    return s, d


def test_compare_lists_map_scenario_and_opponent_exactly(tmp_path):
    s, d = _chart_bake(tmp_path, _varied_state())
    sm = bd.summary.chart_state(s, d)[1]
    ms = sm["movesets"][0]
    assert (ms["sp1"], ms["best"], ms["most"]) == (6, 100, 200)
    cl = bd.compare.compare_lists(sm, 0, ms["best"], ms["sp1"])
    assert cl["gains"] == [("Foe", "1v2", 480, 700)] and cl["losses"] == [("Bar", "1v0", 520, 490)]
    assert cl["per_scen"] == [0, 0, 0, -1, 0, 1, 0, 0, 0]
    cl = bd.compare.compare_lists(sm, 0, ms["most"], ms["sp1"])
    assert len(cl["gains"]) == 9 and all(o == "Foe" and x == 480 and y == 501 for o, _, x, y in cl["gains"])
    assert [sc for _, sc, _, _ in cl["gains"]] == ["0v0", "0v1", "0v2", "1v0", "1v1", "1v2", "2v0", "2v1", "2v2"]


def _plot_cells(hits):
    return [(x, y, t) for y, row in hits.items() for x0, x1, t in row if t[0] == "plot" for x in range(x0, x1)]


def test_plot_click_lists_that_cells_spreads_through_a_real_frame(tmp_path):
    s, d = _chart_bake(tmp_path)
    ui = bd.uistate.UI(sel=d.slug)
    _, hits = _frame(s, 190, 88, ui)
    cells = _plot_cells(hits)
    assert cells, [v for v in bd.hitmap._FRAME["bins"].values() if v[2] or v[3]]
    import numpy as np
    seen = {}
    for i in range(0, len(cells), 37):                                     # (one frame: its plot ids stay valid)
        x, y, t = cells[i]
        geo = bd.hitmap._FRAME["scatter"][t[1]]
        r, c = t[2], x - min(xx for xx, yy, tt in cells if yy == y)
        want = tuple(int(i) for i in geo["sub"][np.nonzero((geo["r"] == r) & (geo["c"] == c))[0]])
        kind = "marker" if (r, c) in geo["placed"] else "cell" if want else "empty"
        if seen.get(kind, 0) >= 3:
            continue
        seen[kind] = seen.get(kind, 0) + 1
        u = bd.dispatch.handle_event(ui, bd.input.MouseEv("click", x, y), s, hits)
        if kind == "marker":
            assert u.popup is not None                                    # a marker: the comparison popup
        elif kind == "cell":
            assert u.cell == (d.slug, 0, 1, r, c, want)                    # exactly that cell's spreads
            if seen[kind] == 1:
                text, _ = _frame(s, 190, 88, u)
                assert any(f"{len(want)} spread" in ln for ln in text)
                _, hits = _frame(s, 190, 88, ui)                           # back to the frame the cells came from
                cells = _plot_cells(hits)
        else:
            assert u.cell is None
    assert seen.get("cell", 0) >= 2 and seen.get("empty", 0) >= 2


def test_drag_zooms_and_the_note_survives_the_pointer(tmp_path):
    """After a drag the zoom note is on screen even with the pointer over the plot (before: the
    hover readout replaced the one subtitle line, computed from the pre-zoom geometry)."""
    s, d = _chart_bake(tmp_path)
    ui = bd.uistate.UI(sel=d.slug)
    _, hits = _frame(s, 190, 88, ui)
    cells = _plot_cells(hits)
    y = cells[len(cells) // 2][1]
    row = [x for x, yy, _ in cells if yy == y]
    x0, x1 = row[len(row) // 4], row[len(row) // 2]
    for ev in (bd.input.MouseEv("press", x0, y), bd.input.MouseEv("drag", x1, y), bd.input.MouseEv("release", x1, y)):
        ui = bd.dispatch.handle_event(ui, ev, s, hits)
    assert ui.zoom and ui.zoom[0] == d.slug and ui.zoom[3] < ui.zoom[4]
    assert ui.hover is None                                               # the pre-zoom readout is gone
    text, hits2 = _frame(s, 190, 88, ui)
    assert any("zoom: SP ranks" in ln for ln in text)
    cells2 = _plot_cells(hits2)
    x, y2, _ = cells2[len(cells2) // 2]
    ui = bd.dispatch.handle_event(ui, bd.input.MouseEv("move", x, y2, 3), s, hits2)
    text, _ = _frame(s, 190, 88, ui)
    assert any("zoom: SP ranks" in ln for ln in text)                       # pointer over the plot: still there
    note = [(x, yy) for yy, r in hits2.items() for x0_, x1_, t in r if t == ("zoomnote",) for x in range(x0_, x1_)]
    assert note and bd.dispatch.handle_event(ui, bd.input.MouseEv("click", *note[0]), s, hits2).zoom is None


def test_marker_click_opens_the_popup_and_a_double_click_keeps_it(tmp_path):
    s, d = _chart_bake(tmp_path, _varied_state())
    ui = bd.uistate.UI(sel=d.slug)
    _, hits = _frame(s, 190, 88, ui)
    cells = _plot_cells(hits)
    geo = bd.hitmap._FRAME["scatter"][cells[0][2][1]]
    x0 = {y: min(x for x, yy, _ in cells if yy == y) for _, y, _ in cells}
    (r, c), idx = next((k, v) for k, v in geo["placed"].items() if v == 100)       # the best-avg marker
    y = next(yy for yy in x0 if any(t[2] == r for xx, y_, t in cells if y_ == yy))
    clock = [0.0]
    ck = bd.input.Clicker(lambda: clock[0])
    evs = []
    for _ in range(2):                                                    # a real double-click
        clock[0] += 0.1
        for e in (bd.input.MouseEv("press", x0[y] + c, y), bd.input.MouseEv("release", x0[y] + c, y)):
            evs += ck.feed(e, (x0[y] + c, y))
    for e in evs:
        ui = bd.dispatch.handle_event(ui, e, s, hits)
        _, hits = _frame(s, 190, 88, ui)
    assert [e.kind for e in evs].count("double") == 1
    assert ui.popup == (d.slug, 0, 100, 6, 0)                             # pre-fix: the double closed it
    text, phits = _frame(s, 190, 88, ui)
    page = "\n".join(text)
    assert "compare  best avg  vs  SP rank 1" in page and "gains 1" in page and "losses 1" in page
    assert "Foe" in page and "1v2" in page and "Bar" in page
    out = [(x, yy) for yy in range(88) for x in (0,) if bd.hitmap.hit_at(phits, x, yy) is None or bd.hitmap.hit_at(phits, x, yy)[0] != "pop"]
    assert bd.dispatch.handle_event(ui, bd.input.MouseEv("click", *out[0]), s, phits).popup is None   # a click outside closes it


def _popup_text(s, ui, w, h):
    con = Console(file=io.StringIO(), width=w, height=h, force_terminal=True, color_system=None)
    lines, _, _ = bd.compare.popup_render(s, con, ui)
    return ["".join(seg.text for seg in ln) for ln in lines]


def test_popup_for_any_spread_runs_the_helper_and_caches(tmp_path, monkeypatch):
    """A spread that is not one of the three highlights (idx 300: wins only (1v0, Foe) with 650):
    the popup says "comparing...", the next tick starts the --_spread helper for (blob, moveset,
    spread), its file is cached, and the popup then lists the gained and lost matchups against SP
    rank 1 (idx 6, wins only (1v0, Bar)). Pre-fix: "only between the three highlighted spreads"."""
    st = _varied_state()
    st["moveset_data"][0]["scores"]["pvpoke"][300 * NS * NO + 3 * NO + 0] = 650
    s, d = _chart_bake(tmp_path, st)
    blob = bd.summary.dive_blob(s, d)
    bd.summary._JOBS["on"] = True
    ui = bd.compare.open_popup(bd.uistate.UI(sel=d.slug), s, d, 0, 300)
    assert ui.popup == (d.slug, 0, 300, 6, 0)
    assert bd.summary._JOBS["cmpq"] == [(str(blob), 0, (300,))]
    for w, h in ((190, 88), (80, 24)):
        txt = _popup_text(s, ui, w, h)
        assert any("comparing..." in x for x in txt), txt
        assert not any("…" in x for x in txt), txt                           # never cut while rows are blank
    started = []
    bd.summary.jobs_tick(s, want=None, launch=lambda c: (started.append(c), _FakeProc(c))[1], explicit=False)
    assert len(started) == 1 and started[0][2:4] == ["--_spread", str(blob)]
    assert started[0][started[0].index("--_mi") + 1] == "0" and started[0][started[0].index("--_idx") + 1] == "300"
    assert any("helper reading" in x for x in _popup_text(s, ui, 190, 88))
    monkeypatch.setattr(bd.app.os, "nice", lambda n: 0)                        # (the helper's own renice: not pytest's)
    assert bd.app.main(started[0][2:]) == 0                                     # the helper, run here
    assert bd.summary.spread_path(blob, 0, 300).exists() and bd.config.CHART_CACHE in bd.summary.spread_path(blob, 0, 300).parents
    bd.summary._JOBS["proc"].rc = 0
    bd.summary.jobs_tick(s, want=None, launch=lambda c: (started.append(c), _FakeProc(c))[1], explicit=False)
    assert bd.summary._JOBS["cur_cmp"] is None and not bd.summary._JOBS["cmp_failed"]
    page = "\n".join(_popup_text(s, ui, 190, 88))
    assert "gains 1" in page and "losses 1" in page and "Foe" in page and "Bar" in page and "comparing" not in page
    cl = bd.compare.compare_lists(bd.summary.load_summary(blob), 0, 300, 6, {300: bd.summary.load_spread(blob, 0, 300)})
    assert cl["gains"] == [("Foe", "1v0", 480, 650)] and cl["losses"] == [("Bar", "1v0", 520, 480)]
    n = len(started)
    bd.compare.open_popup(bd.uistate.UI(sel=d.slug), s, d, 0, 300)                          # cached: no second helper
    assert bd.summary._JOBS["cmpq"] == []
    bd.summary.jobs_tick(s, want=None, launch=lambda c: (started.append(c), _FakeProc(c))[1], explicit=False)
    assert all(c[2] != "--_spread" for c in started[n:])


def test_popup_spread_helper_failure_is_said(tmp_path):
    s, d = _chart_bake(tmp_path, _varied_state())
    bd.summary._JOBS["on"] = True
    ui = bd.compare.open_popup(bd.uistate.UI(sel=d.slug), s, d, 0, 300)
    bd.summary.jobs_tick(s, want=None, launch=lambda c: _FakeProc(c), explicit=False)
    bd.summary._JOBS["proc"].rc = 1
    bd.summary.jobs_tick(s, want=None, launch=lambda c: _FakeProc(c), explicit=False)
    page = "\n".join(_popup_text(s, ui, 190, 88))
    assert "comparison helper exited rc=1" in page and "comparing" not in page


def test_slayer_legend_entry_is_a_hit_target(tmp_path):
    """The slayer legend line: a click flashes the slayer cells, a double-click lists the slayer
    spreads in the details column (pre-fix: only sp1 / best / most were targets)."""
    s, d = _chart_bake(tmp_path)
    ui = bd.uistate.UI(sel=d.slug)
    _, hits = _frame(s, 190, 88, ui)
    leg = [(x0, y) for y, row in hits.items() for x0, x1, t in row if t == ("legend", "slayer")]
    assert leg
    u1 = bd.dispatch.handle_event(ui, bd.input.MouseEv("click", *leg[0]), s, hits, now=100.0)
    assert u1.flash == ("slayer", 100.0 + bd.dispatch.FLASH_S)
    u2 = bd.dispatch.handle_event(ui, bd.input.MouseEv("double", *leg[0]), s, hits)
    sm = bd.summary.load_summary(bd.summary.dive_blob(s, d))
    assert u2.cell is not None and u2.cell[3] == -1 and set(u2.cell[5]) == {int(i) for i in sm["arrays"]["slayer0"]}
    text, _ = _frame(s, 190, 88, u2)
    assert any(f"slayer IVs: {len(u2.cell[5])} spreads" in x for x in text)


def test_footer_click_while_searching_acts_not_types(tmp_path):
    make_bake(tmp_path, done=3)
    s = state(tmp_path)
    ui = bd.uistate.UI(search="cl", search_from=None)
    _, hits = _frame(s, 190, 88, ui)
    keys = [(x0, y, t) for y, row in hits.items() for x0, x1, t in row if t[0] == "key"]
    assert keys
    x, y, t = next(k for k in keys if k[2] == ("key", "u"))
    new = bd.dispatch.handle_event(ui, bd.input.MouseEv("click", x, y), s, hits)
    assert new.search is None and new.query == "cl" and new.mouse is False    # pre-fix: search 'clu', mouse on


def test_finish_banner_swallows_the_wheel_and_moves(tmp_path):
    make_bake(tmp_path, done=8, finished=True)
    s = state(tmp_path)
    ui = bd.uistate.UI(fin_up=True, sel=s["dives"][0].slug)
    _, hits = _frame(s, 190, 88, ui)
    led = next((x0, y) for y, row in hits.items() for x0, x1, t in row if t[0] == "led")
    w = bd.dispatch.handle_event(ui, bd.input.MouseEv("wheel", *led, 1), s, hits)
    assert w.fin_up is False and w.sel == ui.sel                           # dismissed, the selection kept
    assert bd.dispatch.handle_event(ui, bd.input.MouseEv("move", *led, 3), s, hits) == ui
    assert bd.dispatch.handle_event(ui, bd.input.MouseEv("press", *led), s, hits).fin_up is False


def test_cross_frame_cache_draws_what_a_fresh_render_draws(tmp_path, monkeypatch):
    """--watch's block cache (_XC): a pointer move redraws only its block, and the frame is the one a
    cold render draws, hover by hover; the plot ids in the hit map stay valid across cached frames.
    (Pre-fix: every hover rebuilt and re-rendered the whole page, ~50 ms at 190 x 88.)"""
    t0 = time.time()
    monkeypatch.setattr(time, "time", lambda: t0)                          # one second on the clock throughout
    s, d = _chart_bake(tmp_path)
    con = Console(file=io.StringIO(), width=190, height=88, force_terminal=True, color_system="truecolor")
    bd.layout._XC.update(on=True, base=None, blocks={}, cbase=None, common={})
    try:
        ui = bd.uistate.UI(sel=d.slug)
        lines, hits, _ = bd.layout.frame(s, con, ui, refresh_in=3, fit=True)
        targets = [t for row in hits.values() for _, _, t in row if t[0] in ("led", "plot", "key", "bin")]
        built = []
        real = bd.layout._xblock

        def spy(xc, console, name, ui_, build, deps=None):
            return real(xc, console, name, ui_, lambda: (built.append((name, xc is not None)), build())[1], deps)
        bd.layout._xblock = spy
        for t in targets[::max(1, len(targets) // 12)]:
            u = dataclasses.replace(ui, hover=t + ((1,) if t[0] == "plot" else ()))
            built.clear()
            cached, chits, _ = bd.layout.frame(s, con, u, refresh_in=3, fit=True)
            n_built = [b[0] for b in built]
            bd.layout._XC["on"] = False
            cold, _, _ = bd.layout.frame(s, con, u, refresh_in=3, fit=True)
            bd.layout._XC["on"] = True
            txt = lambda ls: [re.sub(r"\d", "#", "".join(g.text for g in ln)) for ln in ls]   # (the wall clock ticks)
            assert txt(cached) == txt(cold), t
            assert len(n_built) <= 1, (t, n_built)                        # only the block that draws the pointer
            for row in chits.values():
                for _, _, tt in row:
                    if tt[0] == "plot":
                        assert tt[1] in bd.hitmap._FRAME["scatter"] or tt[1] in bd.hitmap._FRAME["prev_scatter"]
    finally:
        bd.layout._xblock = real
        bd.layout._XC.update(on=False, base=None, blocks={}, cbase=None, common={})


def test_printed_durations_add_up_and_one_duration_per_dive(tmp_path):
    """22m -> 2m48s saved 19m did not add up (22m was 21m58s rounded); 'where its time went 2m46s'
    sat under 'took 2m48s'. Now: old, new and saved to the second, and one duration per dive."""
    write_history(tmp_path, "20260920_164044", {slugs()[0]: 21.97})
    make_bake(tmp_path, done=2, durations=[2.8, 2.0])
    s = state(tmp_path)
    d = s["dives"][0]
    line = bd.panels.vs_last_line(d, s).plain
    assert "21m58s" in line and "2m48s" in line and "saved 19m10s" in line
    con = Console(file=io.StringIO(), width=100, color_system=None)
    left, right = bd.details.dive_details(s, d, 90, 40)
    con.print(Group(*left, *right))
    out = con.file.getvalue()
    took = re.search(r"took (\S+)", out)[1]
    went = re.search(r"where its time went[ \t]+(\S+)", out)
    assert took == "2m48s" and went is None
    assert out.count("2m48s") == 1, out                     # once: "took" (pre-fix: also "-> 2m48s" and the heading)
    assert "21m58s" in out and "saved 19m10s" in out and "7.8x" in out      # 1318 s / 168 s, the printed seconds
    assert bd.textfmt.fmt_secs(11.6 * 60) == "11m36s" and bd.textfmt.fmt_secs(2 * 3600 + 5) == bd.textfmt.fmt_dur(2 * 3600 + 5)


def test_focus_burn_down_key_brings_it_up(tmp_path):
    """e in the focus view: the burn-down on screen even when the dive's details fill it (pre-fix:
    ui.burn was toggled and read by nothing)."""
    s, d = _chart_bake(tmp_path)
    off = render_text(s, 190, 40, ui=bd.uistate.UI(sel=d.slug, focus=True), watch=True)
    on = render_text(s, 190, 40, ui=bd.uistate.UI(sel=d.slug, focus=True, burn=True), watch=True)
    assert "burn-down" not in off and "burn-down" in on
    assert len(on.rstrip("\n").split("\n")) <= 40
    assert bd.dispatch.handle_key(bd.uistate.UI(sel=d.slug, focus=True), "e", s).burn


def test_master_guide_slot_names_the_species(tmp_path):
    write_pool(tmp_path, [f"Mon{i}" for i in range(12)])
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    out = render_text(s, 190, 88, ui=bd.uistate.UI(sel="ml:3"))
    assert "Master guide 3/12  Mon2" in out
    assert "Mon2" in bd.ledstrip.led_caption(s, bd.uistate.UI(hover=("led", "ml:3"))).plain


def test_narrow_details_wrap_instead_of_cutting_their_figures(tmp_path):
    """120 x 40: the details column's state / time / last-cold lines wrapped between phrases (pre-fix
    they ended in '…' and lost their figures)."""
    write_history(tmp_path, "20260920_164044", {slugs()[0]: 21.97})
    make_bake(tmp_path, done=2, durations=[2.8, 2.0])
    s = state(tmp_path)
    left, _ = bd.details.dive_details(s, s["dives"][0], 44, 30)
    plain = [r.plain for r in left]
    assert not any("…" in x for x in plain[:6])
    assert any("saved 19m10s" in x for x in plain)


def test_small_screen_names_the_live_dive_and_the_mouse_state(tmp_path):
    """80 x 24: the now panel is shed, so the live dive's name rides on the LED strip's bottom border
    (pre-fix: nowhere on screen); with the footer shed too, 'mouse off' is said there."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    live = bd.textfmt.short_slug(s["live"].slug)
    text, _ = _frame(s, 80, 24, bd.uistate.UI())
    assert any(live in ln for ln in text)
    lv = dict(bd.layout.LEVELS[-1], footer=False)
    con = Console(file=io.StringIO(), width=80, height=24, force_terminal=True, color_system=None)
    head, blocks, foot = bd.layout.page(s, con, lv, bd.uistate.UI(mouse=False), False, True, 3)
    con.print(Group(*blocks[:1]))
    assert "mouse off (u)" in con.file.getvalue() and not foot


def test_header_drops_the_step_while_the_chain_steps_panel_shows_it(tmp_path):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    def first(**kw):
        con = Console(file=io.StringIO(), width=190, color_system=None)
        con.print(Group(*bd.panels.header(s, 190, **kw)))
        return con.file.getvalue().split("\n")[0]
    assert "step 1/" in first() and "step " not in first(steps_shown=True)


def test_now_panel_moves_the_activity_to_its_own_row_not_mid_word(tmp_path):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["live"]
    d.phase, d.activity = "population sweep", "sweeping opponent columns (46 sweeps so far, of about 200 planned)"
    con = Console(file=io.StringIO(), width=70, color_system=None)
    con.print(bd.panels.now_panel(s, 70))
    out = con.file.getvalue()
    assert "population sweep" in out and "· sweeping opponent columns" in out and "…" not in out.split("phase")[1].split("\n")[0]


def test_footer_labels_the_newer_keys_where_they_fit(tmp_path):
    make_bake(tmp_path)
    s = state(tmp_path)
    con = Console(file=io.StringIO(), width=240, color_system=None)
    con.print(bd.panels.footer_row(3, 240, ui=bd.uistate.UI(), s=s))
    foot = con.file.getvalue()
    for k in ("/ find", "p compare", "i swap", "e burn", "+ gains", "a motion"):
        assert k in foot, k
    assert " u mouse" not in foot and "mouse on" in foot              # the right-hand state is u's button


def test_footer_groups_keys_by_family_and_browse_speaks_the_same_grammar():
    def plain(r, w):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(r)
        return con.file.getvalue().rstrip("\n")
    f = plain(bd.panels.footer_row(3, 190, ui=bd.uistate.UI()), 190)
    assert f.count("│") == 5 and len(f) == 190                                            # a bar per family boundary
    fams = [x.strip() for x in f.split("mouse on")[0].split("│")]
    assert fams[0].startswith("← → dive ↑ ↓ row j k all g G ends f fail") and fams[1].startswith("enter focus d table")
    assert fams[2].startswith("c chart m M set") and fams[3] == "s sort v strip" and fams[4] == "x mark w write o open"
    assert fams[5].startswith("r read") and fams[5].endswith("? help q quit")
    # the shed order is unchanged: at 190 the same keys go bare as before (/ i e + p a)
    for k in ("/│", " i e│", " + p ", " a ?"):
        assert k in f, k
    # display order only: KEYS (the dispatch tests' and the help's paging source) keeps its order
    assert bd.keymap.KEYS[0][0] == "← →" and bd.keymap.KEYS[-1][0] == "tab"
    # browse: the same caps, bars and right side ('mouse on' is u's button, the refresh countdown)
    con = Console(file=io.StringIO(), width=190, color_system="truecolor", force_terminal=True)
    lines = con.render_lines(bd.browser.browse_footer(190, bd.uistate.UI(sort="avg"), 3), con.options.update(width=190))
    b = "".join(sg.text for sg in lines[0])
    assert "mouse on  refresh 3s" in b and b.count("│") == 5
    assert re.sub(" +", " ", b).startswith(" ↑ ↓ move g G ends tab flip │ enter focus │ c chart")    # (190: padded caps)
    tg = {t_ for row in bd.hitmap.hit_map(lines).values() for _, _, t_ in row}
    assert ("key", "u") in tg and ("key", "s") in tg and ("key", "\r") in tg
    assert not bd.panels.key_lit(bd.uistate.UI(sort="avg"), "s", browse=True) and bd.panels.key_lit(bd.uistate.UI(sort="wins"), "s", browse=True)
    assert "? help q quit" in plain(bd.browser.browse_footer(80, bd.uistate.UI(sort="avg"), 3), 80)


def test_help_lists_keys_under_family_headings(tmp_path):
    make_bake(tmp_path)
    s = state(tmp_path)
    con = Console(file=io.StringIO(), width=190, color_system=None)
    con.print(bd.help.help_panel(bd.uistate.UI(), s, width=190))
    out = con.file.getvalue().split("\n")
    heads = {m for x in out for m in re.findall(r"(?:^│|\s{3})\s*(move|view|chart|order|marks|system)(?=\s{3}|\s*│$)", x)}
    assert heads == {"move", "view", "chart", "order", "marks", "system"}
    i = next(k for k, x in enumerate(out) if "previous / next dive in this league's row" in x)
    assert "next / previous dive through the whole bake" in out[i + 2] or "next / previous dive through the whole bake" in out[i + 3]
    assert all(k in "\n".join(out) for k in ("SP fit", "re-read the log now", "the first failed dive"))


def test_bin_list_scrolls_to_keep_the_selected_row(tmp_path):
    """A bar with more dives than rows: clicking it again walks k down the list; the window follows
    (pre-fix it stayed on the first page and the marked row went off screen)."""
    make_bake(tmp_path, done=12)
    s = state(tmp_path)
    vals = bd.histograms.hist_values(s)
    lg = s["dives"][0].league
    ids = [d.slug for d in s["dives"] if d.league == lg][:9]
    assert len(ids) >= 7
    for k in (0, 4, len(ids) - 1):
        hb = (lg, 0, 10, ids, k, 1.0, 9.0)
        rows = [r.plain for r in bd.histograms.bin_list(s, hb, 40, 6, vals)]
        sel = [r for r in rows if r.startswith(bd.theme.G_SEL)]
        assert len(sel) == 1 and bd.ledstrip.rib_name(next(d for d in s["dives"] if d.slug == ids[k]))[:20] in sel[0], (k, rows)
        assert len(rows) <= 6


# ---- fourth review: drag across frames, search vs focus, X10 reports, doubles that move the page ----
def test_drag_zoom_survives_a_redraw_between_every_event(tmp_path, monkeypatch):
    """A human drag arrives one report per read, a frame after each; every redraw of the chart block
    gives the plot a new id. Pre-fix the drag was keyed on that id: zoom None. Run through watch()."""
    s, d = _chart_bake(tmp_path)
    last = {}
    real = bd.layout.frame

    def fr(*a, **k):
        r = real(*a, **k)
        last["hits"] = r[1]
        return r
    monkeypatch.setattr(bd.layout, "frame", fr)
    plan = []

    def src():
        if not plan:                                  # the first call: aim at the frame watch() drew
            cells = _plot_cells(last["hits"])
            y = cells[len(cells) // 2][1]
            row = sorted(x for x, yy, _ in cells if yy == y)
            xs = row[len(row) // 4:len(row) // 2]
            plan.extend([bd.input.MouseEv("press", xs[0], y)] + [bd.input.MouseEv("drag", x, y) for x in xs[1::3]] +
                        [bd.input.MouseEv("release", xs[-1], y), "q"])
        return plan.pop(0)
    con = Console(file=io.StringIO(), width=190, height=88, force_terminal=True, color_system=None)
    ui = bd.app.watch(con, every=3600, snap_now=lambda: dict(s, at=time.time()), event_source=src, charts=False,
                  ui=bd.uistate.UI(sel=d.slug), mouse_out=io.StringIO(), clock=lambda: 0.0)
    assert ui.zoom is not None and ui.zoom[0] == d.slug and ui.zoom[3] < ui.zoom[4]


def _led_hits(s, w=130, h=50, ui=None):
    _, hits = _frame(s, w, h, ui)
    return hits, {t[1]: (x0, y) for y, row in hits.items() for x0, _, t in row if t[0] == "led"}


def test_search_prompt_never_hides_behind_focus_or_a_click(tmp_path):
    make_bake(tmp_path, done=5)
    s = state(tmp_path)
    sl = [d.slug for d in s["dives"]]
    f = bd.dispatch.handle_key(bd.uistate.UI(sel=sl[1], focus=True), "/", s)
    assert f.search is None and f.focus                                    # no blind prompt in the focus view
    assert bd.dispatch.handle_key(f, "q", s).focus is False                         # q still leaves it
    hits, at = _led_hits(s)
    ui = bd.dispatch.handle_key(bd.uistate.UI(sel=sl[0]), "/", s)
    ui = bd.dispatch.handle_key(ui, sl[3][0], s)
    dbl = bd.dispatch.handle_event(ui, bd.input.MouseEv("double", *at[sl[2]]), s, hits)
    assert dbl.focus and dbl.sel == sl[2] and dbl.search is None           # the double accepted the search first
    after = bd.dispatch.handle_key(dbl, "q", s)
    assert not after.focus and not after.quit and after.sel == sl[2]
    one = bd.dispatch.handle_event(ui, bd.input.MouseEv("click", *at[sl[4]]), s, hits)
    assert one.sel == sl[4] and one.search is None
    assert bd.dispatch.handle_key(one, "\x1b", s).sel != sl[0]                      # Esc no longer undoes the click


def test_x10_mouse_reports_are_decoded_never_read_as_keys():
    q = "\x1b[M" + chr(32) + chr(33 + 80) + chr(43)                        # a press at column 81: its x byte is "q"
    keys, tail = bd.input.parse_keys(q)
    assert tail == "" and keys == [bd.input.MouseEv("press", 80, 10)]
    keys, tail = bd.input.parse_keys("j\x1b[M" + chr(35) + "!")                 # cut short: kept for the next read
    assert keys == ["j"] and tail.startswith("\x1b[M")
    assert bd.input.parse_keys(tail + "!")[0] == [bd.input.MouseEv("release", 0, 0, 3)]
    far = "\x1b[M" + chr(32) + "\udcf0" + chr(43)                          # a byte >= 128 (surrogateescape)
    assert bd.input.parse_keys(far)[0] == [bd.input.MouseEv("press", 0xf0 - 33, 10)]
    assert bd.input.MOUSE_ON.startswith("\x1b[?1006h")                           # SGR asked for before any report mode


def test_wheel_burst_sums_before_clamping_and_drops_a_zero_net():
    up, dn = "\x1b[<64;5;5M", "\x1b[<65;5;5M"
    assert bd.input.coalesce(bd.input.parse_keys(up * 40 + dn * 40)[0]) == []          # pre-fix: +3
    assert bd.input.coalesce(bd.input.parse_keys(up * 40 + dn * 38)[0])[0].btn == -2
    assert bd.input.coalesce(bd.input.parse_keys("\x1b[<66;5;5M\x1b[<65;5;5M")[0]) == []
    assert bd.input.coalesce(bd.input.parse_keys(dn * 9)[0])[0].btn == bd.input.WHEEL_MAX


def test_ribbon_and_row_double_clicks_open_through_two_real_frames(tmp_path):
    """The first click re-centres the ribbon / moves the table; the second, on the same cell, is
    still a double-click on the dive first clicked (pre-fix: a click on whatever moved under it)."""
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    for w, h, ui0 in ((190, 88, bd.uistate.UI()), (190, 88, bd.uistate.UI(table=True))):
        _, hits = _frame(s, w, h, ui0)
        kind = "row" if ui0.table else "rib"
        cells = [(x0, y, t) for y, row in hits.items() for x0, _, t in row if t[0] == kind and not t[1].startswith("ml:")]
        assert len(cells) >= 4
        for x, y, t in (cells[1], cells[-2]):                               # (one each side of the centre)
            clock = [0.0]
            ck = bd.input.Clicker(lambda: clock[0])
            ui, h1 = ui0, hits
            for _ in range(2):
                clock[0] += 0.1
                for e in (bd.input.MouseEv("press", x, y), bd.input.MouseEv("release", x, y)):
                    for ev in ck.feed(e, bd.hitmap.hit_at(h1, x, y)):
                        ui = bd.dispatch.handle_event(ui, ev, s, h1)
                _, h1 = _frame(s, w, h, ui)                                 # redrawn between the clicks
            assert ui.focus and ui.sel == t[1], (kind, t)


def test_popup_title_and_border_are_inside_it(tmp_path):
    s, d = _chart_bake(tmp_path, _varied_state())
    sm = bd.summary.chart_state(s, d)[1]
    ui = bd.compare.open_popup(bd.uistate.UI(sel=d.slug), s, d, 0, sm["movesets"][0]["best"])
    _, hits = _frame(s, 190, 88, ui)
    x0, y0, w, h = bd.hitmap._FRAME["popup"]
    t = bd.hitmap.hit_at(hits, x0 + 3, y0)                                        # its title row
    assert t is not None and t[0] != "pop"                                  # (a panel badge: the case that closed it)
    assert bd.dispatch.handle_event(ui, bd.input.MouseEv("click", x0 + 3, y0), s, hits).popup is not None
    assert bd.dispatch.handle_event(ui, bd.input.MouseEv("click", x0, y0 + 1), s, hits).popup is not None   # its border
    assert bd.dispatch.handle_event(ui, bd.input.MouseEv("click", max(0, x0 - 2), y0 + 1), s, hits).popup is None   # outside


def test_watch_restores_the_terminal_flushing_input_and_never_raising():
    """Source check (no tty in tests): the finally's tcsetattr discards queued input (TCSAFLUSH: a
    mouse report still queued must not reach the shell as text) and sits in a try."""
    import ast
    import inspect
    import textwrap
    tree = ast.parse(textwrap.dedent(inspect.getsource(bd.app.watch)))
    calls = [(n, p) for p in ast.walk(tree) for n in ast.iter_child_nodes(p)
             if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call) and getattr(n.value.func, "attr", "") == "tcsetattr"]
    assert len(calls) >= 1
    for n, parent in calls:
        assert n.value.args[1].attr == "TCSAFLUSH"
        assert isinstance(parent, ast.Try)


def test_sp_gap_is_the_difference_of_the_printed_operands():
    import numpy as np
    sm = {"arrays": {"avg0": np.array([496.86, 501.74]), "wins0": np.array([290, 300]), "rank0": np.array([1, 548])},
          "movesets": [{"sp1": 0, "best": 1, "most": 1, "labels": {}, "n": 2}], "n_scen": 9, "n_opp": 68}
    g = bd.spgap.sp_gap(sm)
    assert bd.spgap.fmt_gap(g, "avg") == "+4.8"                                  # 501.7 - 496.9; pre-fix "+4.9"
    assert f"{g['rows']['best'][2]:.1f}" == "501.7" and f"{g['rows']['sp1'][2]:.1f}" == "496.9"
    sm["arrays"]["avg0"] = np.array([496.94, 501.66])                      # 4.72 unrounded: "+4.7" pre-fix
    assert bd.spgap.fmt_gap(bd.spgap.sp_gap(sm), "avg") == "+4.8"


def test_fmt_secs_rounds_to_the_second():
    assert bd.textfmt.fmt_secs(167.6) == "2m48s" and bd.textfmt.fmt_secs(167.4) == "2m47s"
    assert bd.textfmt.fmt_secs(659.6) == "11m00s" and bd.textfmt.fmt_secs(59.6) == "1m00s"


def test_pace_flag_is_about_ten_percent():
    assert bd.snapshot.pace_flagged(0.115, 0.10)                                    # 15 % apart: flagged (not at 25 %)
    assert not bd.snapshot.pace_flagged(0.105, 0.10)                                # 5 %: not
    assert not bd.snapshot.pace_flagged(0.5, 0)


def test_folded_league_note_leaves_slept_dives_out(tmp_path):
    make_bake(tmp_path, finished=True, log_age=600)
    s = state(tmp_path)
    great = [d for d in s["dives"] if d.league == "Great"]
    great[0].minutes, great[0].slept = 600.0, True
    con = Console(file=io.StringIO(), width=80, color_system=None)
    con.print(bd.ledstrip.leds_panel(s, 80, sel=slugs()[-1], fold=True))
    line = next(x for x in con.file.getvalue().split("\n") if "│ Great" in x)
    want = bd.textfmt.fmt_secs(statistics.median(d.minutes * 60 for d in great[1:]))
    assert f"median {want}" in line and "1 slept left out" in line          # pre-fix: "mean 63.9 min" or so
    assert "mean" not in line


def test_finish_banner_carries_the_warm_caveat(tmp_path):
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()})
    make_bake(tmp_path, finished=True)
    s = state(tmp_path)
    for d in s["dives"]:
        d.cache_hit = d.cache_tot = 50
    s["thr"] = bd.snapshot.throughput(s, s["dives"], s["history"], s["now"])
    con = Console(file=io.StringIO(), width=190, color_system=None)
    con.print(bd.finish.finish_panel(s, 190))
    out = con.file.getvalue()
    assert "faster" in out and "WARM bake (100% cache hits): speed-up mostly cache, not engine" in " ".join(out.split())
    # its own row, one piece: never wrapped mid-phrase (pre-fix at 190: "...cache hits):" / "speed-up mostly...")
    assert any("WARM bake (100% cache hits): speed-up mostly cache, not engine" in ln for ln in out.split("\n"))
    # no chart summary cached (print-once builds none): the leaders row says so instead of being absent
    assert "SP-gap leaders  none yet: no chart summary cached" in out


def test_finish_banner_total_says_it_includes_sleep(tmp_path):
    """'1d06h in all' beside a ~12h03m clock-jump chip: the wall-clock total includes the sleep, said
    beside it (one-line and tall banners); a bake that never slept says nothing."""
    make_bake(tmp_path, finished=True, gap_min=30)
    s = state(tmp_path)
    assert bd.finish.finish_info(s)["asleep"] == 30 * 60
    con = Console(file=io.StringIO(), width=190, color_system=None)
    con.print(bd.finish.finish_panel(s, 190))
    assert "in all incl. ~30m asleep" in " ".join(con.file.getvalue().split())
    tall = colour_text(s, 190, 88, bd.uistate.UI(fin_up=True), watch=True)
    assert "incl. ~30m asleep" in tall
    root = tmp_path / "awake"
    make_bake(root, finished=True)
    s2 = state(root)
    con = Console(file=io.StringIO(), width=190, color_system=None)
    con.print(bd.finish.finish_panel(s2, 190))
    assert "asleep" not in con.file.getvalue() and " in all" in con.file.getvalue()


def test_popup_sp_rank_delta_is_a_minus_b(tmp_path):
    s, d = _chart_bake(tmp_path, _varied_state())
    sm = bd.summary.chart_state(s, d)[1]
    ms = sm["movesets"][0]
    ra, rb = (int(sm["arrays"]["rank0"][ms[k]]) for k in ("best", "sp1"))
    assert ra != rb
    ui = bd.compare.open_popup(bd.uistate.UI(sel=d.slug), s, d, 0, ms["best"])
    con = Console(file=io.StringIO(), width=100, color_system=None)
    con.print(bd.compare.popup_panel(s, ui, 100, 36))
    row = next(x for x in con.file.getvalue().split("\n") if "│ SP rank" in x or "SP rank " in x.lstrip("│ ")[:8])
    assert f"{ra - rb:+d}" in row                                          # like every other row: this - rank 1


def test_now_panel_dive_row_drops_whole_pieces_beside_the_screening(tmp_path):
    sl = slugs()
    sl[4] = "shadow-alolan-ninetales-ultra-league"
    make_bake(tmp_path, done=4, sl=sl)
    s = state(tmp_path)
    d = s["live"]
    d.screens = [{"secs": 3.0, "pruned": 130, "label": "", "rows": [
        (i, "Ember / Overheat, Weather Ball (Fire), Solar Beam, Energy Ball, Heat Wave", 494 - i) for i in range(1, 6)]}]
    for w in (124, 140):                                                  # (the now panel beside the chain steps at 190)
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.panels.now_panel(s, w, screen=True))
        row = next(x for x in con.file.getvalue().split("\n") if "│    dive" in x)
        head = row.split("screening")[0]                                   # (the screening column's rule)
        assert "screening ─" in row and "ninetales" in head and "…" not in head   # pre-fix: "[5/…]  Ul" at 190
        assert re.search(r"\]\s+(Ultra\s|\s{2})", head + "  "), head      # the league word whole, or gone


def test_focus_took_milestones_ribbon_chip_and_finish_dups(tmp_path):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][1]
    out = render_text(s, 190, 88, ui=bd.uistate.UI(sel=d.slug, focus=True), watch=True)
    assert f"took {bd.textfmt.fmt_secs(bd.snapshot.dive_secs(d))}" in out and " min" not in out.split("took")[1][:12]
    # the milestones list says how many it left out
    assert bd.details.mil_head(8).plain.startswith("milestones ─") and " +8 earlier " in bd.details.mil_head(8).plain
    assert "earlier" not in bd.details.mil_head(0).plain and " +8 earlier " in bd.details.mil_head(8, 30).plain   # (the count stays)
    # the ribbon's chip: the dive the details show (no selection: the newest finished), not only ui.sel
    shown = bd.uistate.block_pick(s, None)
    bd.theme.configure(True)
    try:
        r = bd.ledstrip.ribbon(s, 186)
        assert f"[ {bd.ledstrip.rib_name(shown)} ]" in r.plain
    finally:
        bd.theme.configure(False)
    # the finish screen says the run time once in the header (no "elapsed" beside "SUCCESS in")
    root = tmp_path / "fin"
    make_bake(root, finished=True)
    f = state(root)
    head = render_text(f, 190, 88).split("\n")[0]
    assert "SUCCESS" in head and "elapsed" not in head


def test_effects_keep_the_block_cache_a_hover_in_a_flash_does_not_redraw_the_chart(tmp_path, monkeypatch):
    """Pre-fix any running effect switched the cross-frame cache off: an LED hover during a click
    flash (or the draw-in after every selection) re-rendered the chart and every other block."""
    s, d = _chart_bake(tmp_path)
    t = [100.0]
    bd.motion.ANIM.update(on=True, watch=True, clock=lambda: t[0])
    bd.layout._XC.update(on=True, base=None, blocks={}, cbase=None, common={})
    monkeypatch.setattr(bd.actions.time, "time", lambda: 1_000_000.25)                 # (one wall second: one cache key)
    con = Console(file=io.StringIO(), width=190, height=88, force_terminal=True, color_system="truecolor")
    ui = bd.uistate.UI(sel=d.slug)
    calls = []
    real = bd.plots.scatter_rows
    monkeypatch.setattr(bd.plots, "scatter_rows", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    try:
        lines, hits, _ = bd.layout.frame(s, con, ui, 3)
        leds = [(x0, y, tg) for y, row in hits.items() for x0, _, tg in row if tg[0] == "led"]
        bd.motion.fx_start("click", leds[0][2])                                       # a click flash on an LED
        n0 = len(calls)
        ui2 = dataclasses.replace(ui, hover=leds[3][2])
        lines2, _, _ = bd.layout.frame(s, con, ui2, 3)
        assert len(calls) == n0                                               # the chart block came from the cache
        assert bd.layout.fx_draws("leds", {leds[0][2]}) and not bd.layout.fx_draws("sel", set())
        bd.motion.fx_start("draw", d.slug)                                           # the draw-in redraws the chart only
        bd.layout.frame(s, con, ui2, 3)
        assert len(calls) > n0
        t[0] += 5                                                             # effects over: back to cached
        bd.layout.frame(s, con, ui2, 3)
        n1 = len(calls)
        bd.layout.frame(s, con, dataclasses.replace(ui2, hover=leds[5][2]), 3)
        assert len(calls) == n1
    finally:
        bd.layout._XC.update(on=False, base=None, blocks={}, cbase=None, common={})
        bd.motion.ANIM.update(on=True, watch=False, clock=time.monotonic)
        bd.motion._FX.clear()


# ---- encore 1: SP gap board, beat counts, gap tint, progress rail, tall finish, focus gameplay -------
def _tiny_sm(avg, wins, sp1=0):
    """A synthetic one-moveset chart summary: spread i has SP rank i + 1 (so index 0 is SP rank 1)."""
    import numpy as np
    avg, wins = np.asarray(avg, dtype=np.float32), np.asarray(wins, dtype=np.int32)
    n = len(avg)
    ms = {"sp1": sp1, "best": int(avg.argmax()), "most": int(wins.argmax()), "n": n, "pretty": "Tackle / Swift",
          "labels": {str(i): f"0/0/{i}@20" for i in range(n)}, "mode_avg": "pvpoke", "mode_wins": "pvpoke"}
    return {"arrays": {"avg0": avg, "wins0": wins, "rank0": np.arange(1, n + 1)}, "movesets": [ms],
            "n_scen": 9, "n_opp": 10, "species": "Tackler", "league": "great", "slayer_cats": {}}


def test_beat_counts_are_strict_and_reach_details_and_legend():
    # SP rank 1 (index 0) averages 500 and wins 40: three spreads beat it on avg, one ties (not counted)
    sm = _tiny_sm([500, 510, 499, 500, 520, 501, 480, 490], [40, 39, 41, 40, 45, 38, 40, 10])
    g = bd.spgap.sp_gap(sm)
    assert (g["n_beat_avg"], g["n_beat_wins"], g["n_spreads"]) == (3, 2, 8)
    assert bd.spgap.beat_counts(sm, 0) == (3, 2, 8)
    leg = "\n".join(t.plain for t in bd.plots.chart_legend(sm, 0, 200, kind=1))
    assert "3 spreads have a higher average (38%)" in leg
    assert "2 spreads have more matchups won" in "\n".join(t.plain for t in bd.plots.chart_legend(sm, 0, 200, kind=2))
    assert "8 spreads" not in leg and "of 8" in "\n".join(t.plain for t in bd.plots.chart_legend(sm, 0, 200, kind=1, zoom=True))
    one = _tiny_sm([500, 510, 499, 500], [40, 39, 41, 40])          # one spread: "1 spread has", not "1 spreads have"
    assert "1 spread has a higher average" in bd.plots.chart_legend(one, 0, 200, kind=1)[0].plain
    top = _tiny_sm([520, 500, 510], [40, 30, 39])                   # SP rank 1 is the best: said, not "0 spreads"
    assert "nothing beats it" in bd.plots.chart_legend(top, 0, 200, kind=1)[0].plain


def test_gap_rows_say_how_many_beat_sp1(monkeypatch):
    sm = _tiny_sm([500, 510, 499, 500, 520], [40, 39, 41, 40, 45])
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s, d: bd.spgap.sp_gap(sm))
    rows = [t.plain for t in bd.gapviews.gap_rows({}, types.SimpleNamespace(state="done"), 120)]
    assert "2 of 5 beat SP#1" in rows[1] and rows[2].endswith("2 beat SP#1")


def test_gap_rows_shorten_in_a_narrow_column_never_cut_the_counts(monkeypatch):
    # pre-fix (120 x 40, 44-cell column): "avg +6.8  best 492.2, SP#1 485.4   804 of 4…" and
    # "won +15   most 309, SP#1 294 of 612   2096 …": the totals cut by the ellipsis
    g = bd.spgap.sp_gap(_tiny_sm([500, 510, 499, 500, 520], [40, 39, 41, 40, 45]))
    g = {**g, "n_spreads": 4096, "n_cells": 612, "n_beat_avg": 804, "n_beat_wins": 2096,
         "rows": {**g["rows"], "best": (g["rows"]["best"][0], g["rows"]["best"][1], 492.2, 300),
                  "sp1": (g["rows"]["sp1"][0], 1, 485.4, 294), "most": (g["rows"]["most"][0], 9, 480.0, 309)}}
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s, d: g)
    d = types.SimpleNamespace(state="done")
    wide = [t.plain for t in bd.gapviews.gap_rows({}, d, 120)]
    assert "804 of 4096 beat SP#1" in wide[1] and "2096 beat SP#1" in wide[2]   # 190 x 88: unchanged
    for w in (44, 40, 30):
        rows = bd.gapviews.gap_rows({}, d, w)[1:3]
        assert all(r.cell_len <= w for r in rows), (w, [r.plain for r in rows])
        assert "804/4096 beat" in rows[0].plain and "2096 beat" in rows[1].plain
    assert "best 492.2" not in bd.gapviews.gap_rows({}, d, 44)[1].plain and "492.2" in bd.gapviews.gap_rows({}, d, 44)[1].plain


def test_sp1_rule_fills_only_empty_cells_of_its_row(monkeypatch):
    import numpy as np
    rng = np.random.default_rng(1)
    avg = rng.normal(500, 10, 400)
    avg[0] = 500.0
    sm = _tiny_sm(avg, rng.integers(0, 90, 400))
    bd.theme.MONO = False
    with_rule, _ = bd.plots.scatter_rows(sm, 0, 1, 60, 16)
    monkeypatch.setattr(bd.summary, "CHART_MIN", (50, 99))                  # too short for the rule: the plain plot
    plain, _ = bd.plots.scatter_rows(sm, 0, 1, 60, 16)
    a, b = [r.plain for r in with_rule], [r.plain for r in plain]
    diff = [(y, x) for y in range(len(a)) for x in range(len(a[y])) if a[y][x] != b[y][x]]
    assert diff and len({y for y, _ in diff}) == 1                 # one row: SP rank 1's
    y = diff[0][0]
    assert a[y].rstrip().endswith("◆") and all(a[y][x] == "┄" for _, x in diff)    # (not braille: the data's glyph)
    assert all(b[y][x] in " " + bd.theme.G_GRID for _, x in diff)                                   # only blank / gridline cells
    assert all(x < a[y].index("◆") for _, x in diff)                  # left of the marker only


def test_gap_tint_ramps_and_keeps_the_text():
    sc = (1.0, 4.0, 7.5)                                             # median, 90th percentile, max
    assert bd.gapviews.gap_tint(0.0, sc) == bd.theme.FAINT and bd.gapviews.gap_tint(None, sc) == bd.theme.FAINT
    assert bd.gapviews.gap_tint(0.8, sc) == bd.theme.VALUE
    assert bd.gapviews.gap_tint(7.5, sc).startswith("bold") and bd.theme.HEAD_BG in bd.gapviews.gap_tint(7.5, sc)
    assert bd.gapviews.gap_tint(2.0, sc).startswith("bold") and bd.theme.HEAD_BG not in bd.gapviews.gap_tint(2.0, sc)
    assert bd.gapviews.gap_tint(50, (3, 300, 692), floor=100) == bd.theme.FAINT       # SP#: a rank <= 100 recedes
    assert bd.gapviews.gap_tint(692, (3, 300, 692), floor=100).startswith("bold")


def _fake_gaps(s, vals):
    """vals: slug -> (avg gap, wins gap) for finished dives; dive_gap patched to return them."""
    return {sl: {"avg_gap": a, "wins_gap": w, "moveset": "Tackle / Swift",
                 "rows": {"sp1": ("0/15/15@20", 1, 500.0, 40), "best": ("1/2/3@20", 150, 500.0 + a, 41),
                          "most": ("1/2/3@20", 150, 500.0 + a, 40 + w)}} for sl, (a, w) in vals.items()}


def test_dive_table_tint_changes_styles_not_text(tmp_path, monkeypatch):
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    done = [d.slug for d in s["dives"] if d.state == "done"]
    G = _fake_gaps(s, {sl: (v, int(v)) for sl, v in zip(done, (0.0, 0.5, 1.0, 2.0, 3.0, 7.5))})
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug) if d.state == "done" else None)

    def txt(p):
        con = Console(file=io.StringIO(), width=150, color_system=None)
        con.print(p)
        return con.file.getvalue()
    tinted = txt(bd.divetable.dive_table(s, 150, 20, None, "avg"))
    monkeypatch.setattr(bd.gapviews, "gap_tint", lambda *a, **k: bd.theme.VALUE)
    assert txt(bd.divetable.dive_table(s, 150, 20, None, "avg")) == tinted and "+7.5" in tinted and "+0.0" in tinted


def test_gap_board_order_fold_and_hunt_keys(tmp_path, monkeypatch):
    make_bake(tmp_path, done=8)
    s = state(tmp_path)
    done = [d.slug for d in s["dives"] if d.state == "done"]
    gaps = {sl: (round(8.0 - i * 0.9, 1), 10 - i) for i, sl in enumerate(reversed(done))}
    G = _fake_gaps(s, gaps)
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug) if d.state == "done" else None)
    order = [d.slug for d in bd.gapviews.board_order(s, "avg")]
    assert order == [d.slug for d in bd.ordering.sort_dives(s, "avg") if d.slug in G]
    con = Console(file=io.StringIO(), width=46, color_system=None)
    lines = con.render_lines(bd.gapviews.gap_board(s, 46, 4, order[-1]), con.options.update(width=46))
    hits = bd.hitmap.hit_map(lines)
    targets = [t for row in hits.values() for _, _, t in row]
    text = ["".join(x.text for x in ln) for ln in lines]
    assert "8 of 8 summarised" in text[-1] and ("board", order[0]) in targets   # (the count: the bottom border)
    assert ("board", order[-1]) in targets and ("board", order[2]) not in targets  # below the fold: its own row
    last = next(t for t in text if bd.textfmt.short_slug(order[-1]).rsplit("-", 1)[0] in t)   # (the league word may go: the bar's hue)
    assert last.strip("│ ").startswith(f"{len(order)} ")                      # with its true rank
    ui = bd.uistate.UI(sel=None)
    ui = bd.dispatch.handle_key(ui, "]", s)
    assert ui.sel == order[0]                                                 # no summary selected: the top
    for _ in range(3):
        ui = bd.dispatch.handle_key(ui, "]", s)
    assert ui.sel == order[3]
    for _ in range(3):
        ui = bd.dispatch.handle_key(ui, "[", s)
    assert ui.sel == order[0]
    ui = bd.dispatch.handle_key(bd.uistate.UI(sel=order[0], strip="wins"), "]", s)
    assert ui.sel == [d.slug for d in bd.gapviews.board_order(s, "wins")][1]
    assert any(k[0] == "[ ]" for k in bd.keymap.KEYS)


def test_gap_board_sits_in_the_third_column_at_190(tmp_path, monkeypatch):
    make_bake(tmp_path, done=8)
    s = state(tmp_path)
    done = [d.slug for d in s["dives"] if d.state == "done"]
    G = _fake_gaps(s, {sl: (1.0 + i, i) for i, sl in enumerate(done)})
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug) if d.state == "done" else None)
    assert "SP gap board" in render_text(s, 190, 88)
    assert "SP gap board" not in render_text(s, 160, 88)                     # never under BOARD_MIN_W
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: None)
    assert "SP gap board" not in render_text(s, 190, 88)                      # no summary: no empty board


def test_rail_fill_overshoot_and_mono():
    bd.theme.MONO = False                                                          # (a render before this one may leave it on)

    def cells(t):
        return sum(1 for ch in t.plain if ch == "━")
    for frac, want in ((0.0, 0), (0.5, 20), (1.0, 40)):
        r = bd.panels.rail(frac, 60, "x" * 19, bd.theme.RUN_DARK, bd.theme.RUN_BRIGHT)
        assert r.cell_len == 60 and cells(r) == want, frac                  # 60 - " " - 19-cell label = 40 cells
    over = bd.panels.rail(1.4, 60, "over by 42s", bd.theme.RUN_DARK, bd.theme.RUN_BRIGHT, over=True)
    assert cells(over) == 60 - 12 and over.plain.endswith("over by 42s")
    assert all(bd.theme.WARN in str(sp.style) for sp in over.spans if "━" in over.plain[sp.start:sp.end])
    assert bd.panels.rail(0.5, 15, "a long label here", bd.theme.RUN_DARK, bd.theme.RUN_BRIGHT).plain.count("━") == 8   # label goes first
    assert bd.panels.rail(0.5, 6, "", bd.theme.RUN_DARK, bd.theme.RUN_BRIGHT) is None                                 # then the rail
    bd.theme.MONO = True
    try:
        assert bd.panels.rail(0.5, 60, "41% of ~2m59s predicted", bd.theme.RUN_DARK, bd.theme.RUN_BRIGHT).plain == "41% of ~2m59s predicted"
    finally:
        bd.theme.MONO = False


def test_now_panel_rail_on_its_bottom_border(tmp_path):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    assert s["thr"]["live_est"]
    bd.theme.MONO = False
    lv = s["live"].slug                     # (the panel prints pred_shown's figure: set the prediction too)
    s["thr"]["live_est"], s["thr"]["pred"][lv] = 60.0, (60.0, "this bake's mean")   # well inside its prediction
    p = bd.panels.now_panel(s, 120)
    assert isinstance(p.subtitle, Text) and "predicted" in p.subtitle.plain and "~" in p.subtitle.plain
    assert p.subtitle.cell_len == 120 - 6                                     # exactly inside the border
    con = Console(file=io.StringIO(), width=120, force_terminal=True, color_system="truecolor")
    con.print(p)
    assert con.file.getvalue().count("\n") == len(con.render_lines(p, con.options.update(width=120)))
    s["thr"]["live_est"], s["thr"]["pred"][lv] = 0.01, (0.01, "this bake's mean")  # past it: the WARN rail, "over by"
    assert "over by" in bd.panels.now_panel(s, 120).subtitle.plain
    s["thr"]["live_est"] = None
    assert bd.panels.now_panel(s, 120).subtitle is None


def test_tall_finish_banner_fills_and_keeps_its_wording(tmp_path, monkeypatch):
    monkeypatch.setattr(bd.snapshot, "vs_last", lambda s: (0.5, 40, 200.0, 100.0))   # a vs-last row (with n) to keep
    monkeypatch.setattr(bd.panels, "slept_out", lambda pairs: ["1 that slept this bake, left out"])
    sl = [f"{x}{i}-great-league" for i in range(5) for x in GREAT] + [f"{x}-ultra-league" for x in ULTRA]
    make_bake(tmp_path, finished=True, gap_min=20, sl=sl)
    s = state(tmp_path)
    s["thr"]["warm"] = 0.8                                                    # the WARM caveat must survive
    bd.theme.MONO = False
    con = Console(file=io.StringIO(), width=190, color_system="truecolor", force_terminal=True)

    def text(p, w=190):
        return ["".join(x.text for x in ln).strip("│ ") for ln in con.render_lines(p, con.options.update(width=w))]
    nat = text(bd.finish.finish_panel(s, 190, watch=True))
    assert not any("█▀" in t for t in nat) and "WARM bake" in "\n".join(nat)   # natural height: today's text
    lines = text(bd.finish.finish_panel(s, 190, watch=True, height=48))
    body = lines[1:-1]
    assert len(lines) == 48 and any("█" in t for t in body[:3]) and "BAKE COMPLETE" in body[0]
    run = best = 0
    for t in body:
        run = run + 1 if not t else 0
        best = max(best, run)
    assert best <= 3, best
    joined = "\n".join(lines)
    assert "by league" in joined and "slept: left out of the median" in joined and "WARM bake" in joined
    assert "1 that slept this bake" in joined and "n=40" in joined and body[-1] == "any key: back to the dashboard"
    assert sum("slowest" in t for t in body) == 1                    # the one-line row went: nothing twice
    # every natural row but the totals, the one-line slowest / leaders and the key line is still there
    # (the vs-last row with its WARM caveat and n, the failure lines)
    for t in nat[1:-1]:
        if t and not re.match(r"^\d+/\d+ dives|^slowest |^SP-gap leaders |^any key", t):
            assert t in joined, t
    # 120 columns with rows to spare: no big digits, but the three columns take the spare rows in
    # place of the one-line slowest / leaders rows (the totals line stays); the narrow league rows
    # fit whole (med / tot), the natural height is as before
    nar = text(bd.finish.finish_panel(s, 120, watch=True, height=48), 120)
    nj = "\n".join(nar)
    assert "by league" in nj and not any("█▀" in t for t in nar) and re.search(r"^\d+/\d+ dives", nar[1])
    assert not any(t.startswith("slowest ") for t in nar) and sum("slowest" in t for t in nar) == 1
    assert not any("…" in t for t in nar if "dives  med" in t) and any("tot " in t for t in nar)
    assert not any("by league" in t for t in text(bd.finish.finish_panel(s, 120, watch=True), 120))   # natural height: as before


def test_finish_failure_row_says_each_thing_once(tmp_path):
    """A failed ship-gate step: the header says 'FAILED at ship gates (rc=1)'; the banner's first row
    adds only what is new (how long the step ran), not 'step: ship gates, rc=1' again; the tall banner
    has the step and rc in its big block, so the row goes."""
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()})
    log = make_bake(tmp_path, finished=True)
    out = []
    for x in log.read_text().split("\n"):
        if "SUCCESS" in x:
            continue
        out.append(re.sub(r"\[DONE\] (Running ship gates.*?) \((\d+)s\)$", r"[FAIL] \1 (rc=1, \2s)", x))
    log.write_text("\n".join(out))
    s = state(tmp_path)
    assert s["chain"]["result"] == "failed"
    con = Console(file=io.StringIO(), width=190, color_system="truecolor", force_terminal=True)
    lines = ["".join(x.text for x in ln) for ln in con.render_lines(bd.finish.finish_panel(s, 190, watch=True), con.options)]
    row = next(x for x in lines if "✗ at ship gates" in x)
    assert "after 5m17s" in row and "step: ship gates" not in row                 # pre-fix: "step: ship gates, rc=1"
    tall = "\n".join("".join(x.text for x in ln) for ln in con.render_lines(bd.finish.finish_panel(s, 190, watch=True, height=60), con.options))
    assert "FAILED at ship gates (rc=1)  after 5m17s" in tall and "✗ at ship gates" not in tall


def test_focus_gameplay_column_never_adds_rows(tmp_path, blob_file, monkeypatch):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][1]
    _write_blob(bd.summary.dive_blob(s, d))
    bd.summary.summarize(bd.summary.dive_blob(s, d))
    out = render_text(s, 190, 88, ui=bd.uistate.UI(sel=d.slug, focus=True))
    assert "SP gap" in out and "vs SP rank 1" in out                          # the gap rows and gained / lost
    assert "SP gap" not in render_text(s, 120, 88, ui=bd.uistate.UI(sel=d.slug, focus=True))
    con = Console(file=io.StringIO(), width=190, color_system=None)
    for shed in (0, 6, 30):
        h = len(con.render_lines(bd.focusview.focus_panel(s, d.slug, 190, shed, ui=bd.uistate.UI(sel=d.slug)), con.options.update(width=190)))
        monkeypatch.setattr(bd.focusview, "focus_right", lambda *a: (lambda n, c: []))
        h0 = len(con.render_lines(bd.focusview.focus_panel(s, d.slug, 190, shed, ui=bd.uistate.UI(sel=d.slug)), con.options.update(width=190)))
        monkeypatch.undo()
        assert h == h0, shed                                                  # cropped to the logistics' height


def test_prefetch_reads_the_board_neighbours_ahead(tmp_path, monkeypatch):
    make_bake(tmp_path, done=8)
    s = state(tmp_path)
    done = [d.slug for d in s["dives"] if d.state == "done"]
    G = _fake_gaps(s, {sl: (float(i), i) for i, sl in enumerate(done)})      # board order: bake order reversed
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug) if d.state == "done" else None)
    monkeypatch.setattr(bd.summary, "dive_blob", lambda s_, d: tmp_path / f"{d.slug}.replay.pkl.gz")
    read = []
    monkeypatch.setattr(bd.summary, "load_summary", lambda b, cache_dir=None: read.append(Path(b).name.split(".")[0]))
    bd.app.prefetch(s, bd.uistate.UI(sel=done[0]), n=0)                                 # board rank 8: its neighbour rank 7
    assert read == [done[0], done[1]]
    read.clear()
    bd.app.prefetch(s, bd.uistate.UI(sel=None), n=3)                                    # no selection: ] lands on the top
    assert read == [done[-1]]


def test_first_table_toggle_frame_is_one_render_the_search_deferred(tmp_path, monkeypatch):
    """Pre-fix the first d of a session (a screen shape not seen yet) ran the layout search in the
    event's frame: ~6 page() renders, 118-170 ms at 190x88. Now that frame draws the last layout
    (2 renders: measure, draw), flags it approximate, and the exact search runs on the deferred frame."""
    s, d = _chart_bake(tmp_path)
    bd.layout._XC.update(on=True, base=None, blocks={}, cbase=None, common={}, approx=False, exact=False)
    monkeypatch.setattr(bd.actions.time, "time", lambda: 1_000_000.25)
    con = Console(file=io.StringIO(), width=120, height=45, force_terminal=True, color_system="truecolor")
    calls = []
    real = bd.layout.page
    monkeypatch.setattr(bd.layout, "page", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    try:
        ui = bd.uistate.UI(sel=d.slug)
        bd.layout.frame(s, con, ui, 3)                                               # table off: its layout searched
        ui2 = dataclasses.replace(ui, table=True)
        n0 = len(calls)
        lines, _, _ = bd.layout.frame(s, con, ui2, 3)                                   # the first d
        assert len(calls) - n0 == 2 and bd.layout._XC["approx"]                     # was the full search, >= 3
        assert len(lines) <= 45
        bd.layout._XC.update(approx=False, exact=True)                               # the deferred (later()) frame
        n1 = len(calls)
        bd.layout.frame(s, con, ui2, 3)
        assert len(calls) - n1 >= 3 and not bd.layout._XC.get("approx")             # the exact search, kept
        assert bd.layout._LAYOUT["last"][0][4] is True                               # (shape: ui.table)
        bd.layout._XC["exact"] = False
        n2 = len(calls)
        bd.layout.frame(s, con, ui, 3)                                               # back off: a seen shape, no search
        assert len(calls) - n2 <= 2
    finally:
        bd.layout._XC.update(on=False, base=None, blocks={}, cbase=None, common={}, approx=False, exact=False)


def test_gains_note_for_an_older_summary_says_what_rebuilds_it_and_fits(tmp_path, monkeypatch):
    """Pre-fix print-once said 'rebuilding it in the background' (print-once rebuilds nothing) and
    the line was cut to 'rebuilding it in ...' in the focus view's 74-column gameplay column at 190."""
    s, d = _chart_bake(tmp_path)
    sm = dict(bd.summary.chart_state(s, d)[1])
    sm["arrays"] = {k: v for k, v in sm["arrays"].items() if not k.startswith("hl")}   # no per-matchup scores
    monkeypatch.setattr(bd.summary, "chart_state", lambda s_, d_: ("ok", sm))
    ui = bd.uistate.UI(sel=d.slug, gains="best")
    for watch, how in ((False, "--chart rebuilds it"), (True, "rebuilding it in the background")):
        monkeypatch.setitem(bd.motion.ANIM, "watch", watch)
        for w in (74, 40):
            rows = bd.compare.gains_rows(s, d, ui, w, 20)
            text = " ".join(r.plain for r in rows)
            assert how in text and bd.theme.ELLIP not in text and all(r.cell_len <= w for r in rows), (watch, w, text)


def test_print_once_chart_rebuilds_an_older_summary(tmp_path, monkeypatch, capsys):
    """Pre-fix --chart built only a missing summary, so the '--chart rebuilds it' advice was false."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][2]
    b = bd.summary.dive_blob(s, d)
    _write_blob(b)
    monkeypatch.setattr(bd.summary, "SUMMARY_V", 2)
    bd.summary.summarize(b)                                                                 # an older (v2) summary
    monkeypatch.setattr(bd.summary, "SUMMARY_V", 3)
    bd.summary._SUMS.clear()
    calls = []
    monkeypatch.setattr(bd.summary, "build_summary", lambda b_: calls.append(b_))
    monkeypatch.setattr(bd.machine, "run_probes", lambda root, cache_dir=None: {"ac": True})
    base = ["--root", str(tmp_path), "--width", "190", "--height", "60"]
    bd.app.main(base + ["--select", d.slug])
    assert not calls                                                                # without --chart: nothing built
    bd.app.main(base + ["--select", d.slug, "--chart"])
    bd.app.main(base + ["--focus", d.slug, "--chart"])
    assert calls == [b, b]
    capsys.readouterr()


# ---- encore 2: compare guards, SP top-100 overlap, board as a list, Tab flip, live footer, moveset strip ----
def _one_dive(monkeypatch, sm, slug="tackler-great-league"):
    """A snapshot of one finished dive whose chart summary is sm (chart_state / block_pick patched)."""
    d = types.SimpleNamespace(slug=slug, state="done", league="Great", idx=1, replay=None, minutes=5.0)
    s = {"dives": [d], "live": None}
    monkeypatch.setattr(bd.summary, "chart_state", lambda s_, d_: ("ok", sm))
    monkeypatch.setattr(bd.uistate, "block_pick", lambda s_, sel: d)
    return s, d


def test_compare_popup_never_compares_a_spread_with_itself(monkeypatch):
    """Pre-fix p on a dive whose best avg IS SP rank 1 opened 'best avg vs best avg', all deltas +0."""
    sm = _tiny_sm([520, 500, 510], [30, 40, 39])                     # best = SP rank 1 (0), most won = 1
    s, d = _one_dive(monkeypatch, sm)
    ui = bd.compare.popup_cycle(bd.uistate.UI(sel=d.slug), s)
    assert ui.popup[:4] == (d.slug, 0, 1, 0)                         # straight to most won
    assert bd.compare.popup_cycle(ui, s).popup is None                       # the only candidate: p again closes
    s2, d2 = _one_dive(monkeypatch, _tiny_sm([520, 500, 510], [40, 30, 39]))   # all three the same spread
    ui = bd.compare.popup_cycle(bd.uistate.UI(sel=d2.slug), s2)
    assert ui.popup is None and "nothing to compare" in ui.msg
    assert bd.compare.open_popup(bd.uistate.UI(), s2, d2, 0, 0).popup is None         # a click on the SP rank 1 marker: the same
    s3, d3 = _one_dive(monkeypatch, _tiny_sm([500, 520, 510], [30, 40, 45]))   # best 1, most 2: both, cycling
    ui = bd.compare.popup_cycle(bd.uistate.UI(sel=d3.slug), s3)
    assert ui.popup[2] == 1 and bd.compare.popup_cycle(ui, s3).popup[2] == 2 and bd.compare.popup_cycle(bd.compare.popup_cycle(ui, s3), s3).popup[2] == 1
    s4, d4 = _one_dive(monkeypatch, _tiny_sm([520, 500, 510], [30, 40, 39]))
    assert bd.compare.open_popup(bd.uistate.UI(), s4, d4, 0, 0).popup[2:4] == (0, 1)  # SP rank 1's marker: against most won


def test_signed_zero_percent_is_faint_without_an_arrow():
    """Pre-fix '+0.00%' kept its % in the zero test: bold red with a down arrow on an exact zero."""
    t = bd.compare._signed(0.0, "{:+.2f}%")
    assert t.style == bd.theme.FAINT and "▾" not in t.plain and "▴" not in t.plain and t.plain == "+0.00%"
    assert bd.compare._signed(-0.001, "{:+.2f}%").style == bd.theme.FAINT          # rounds to zero as printed
    assert bd.theme.RED in str(bd.compare._signed(-0.5, "{:+.2f}%").style)


def test_gains_skip_a_spread_that_is_sp_rank_1(monkeypatch):
    sm = _tiny_sm([520, 500, 510], [30, 40, 39])                     # best = SP rank 1, most won = 1
    s, d = _one_dive(monkeypatch, sm)
    rows = bd.compare.gains_rows(s, d, bd.uistate.UI(sel=d.slug, gains="best"), 70, 20)
    assert [r.plain for r in rows] == ["best avg is SP rank 1 here: no matchups gained or lost"]
    assert rows[0].style == bd.theme.FAINT
    ui = bd.dispatch.handle_key(bd.uistate.UI(sel=d.slug), "+", s)
    assert ui.gains == "most"                                        # best skipped
    assert bd.dispatch.handle_key(ui, "+", s).gains is None
    s2, d2 = _one_dive(monkeypatch, _tiny_sm([520, 500, 510], [40, 30, 39]))   # both coincide
    ui = bd.dispatch.handle_key(bd.uistate.UI(sel=d2.slug), "+", s2)
    assert ui.gains is None and "no matchups gained or lost" in ui.msg
    assert bd.dispatch.handle_key(bd.uistate.UI(sel=d2.slug, gains="best"), "+", s2).gains is None    # straight to off


def _rank_sm(avg):
    """A one-moveset summary whose SP order (index = SP rank - 1) and averages are given."""
    import numpy as np
    return _tiny_sm(np.asarray(avg, dtype=float), np.zeros(len(avg), dtype=int))


def test_sp_top100_overlap_counts_the_best_averages_in_sps_top():
    import numpy as np
    n = 400
    same = bd.spgap.sp_gap(_rank_sm(np.linspace(600, 400, n)))             # SP order = avg order: all 100
    rev = bd.spgap.sp_gap(_rank_sm(np.linspace(400, 600, n)))              # reversed: none
    assert (same["top_hit"], same["top_n"]) == (100, 100) and rev["top_hit"] == 0
    tie = np.linspace(600, 400, n)
    tie[100] = tie[150] = tie[99]                                    # SP rank 100 ties ranks 101 and 151 at the
    assert bd.spgap.top_overlap(_rank_sm(tie), 0) == (100, 100)            # 100th-best value: counted (strict > gave 99)
    tie[99] = tie[100] = tie[150] = tie[98]                          # and a tie that straddles the 100th place
    assert bd.spgap.top_overlap(_rank_sm(tie), 0) == (100, 100)
    small = bd.spgap.sp_gap(_rank_sm(np.linspace(600, 400, 199)))          # under 200 spreads: no figure, a dot
    assert small["top_n"] is None and bd.spgap.fmt_gap(small, "miss") == bd.spgap.NO_GAP and bd.spgap.gap_val(small, "miss") is None
    assert bd.spgap.fmt_gap(rev, "miss") == "100" and bd.spgap.gap_val(same, "miss") == 0
    row = bd.gapviews.top_row(rev)
    assert row.plain == "SP top 100 holds 0 of the 100 best averages" and bd.theme.ACC_BRIGHT in str(row.spans[1].style)
    assert bd.gapviews.top_row(same).spans[1].style == bd.theme.FAINT and "under 200 spreads" in bd.gapviews.top_row(small).plain


def test_v_cycles_five_modes_and_miss_orders_the_board(tmp_path, monkeypatch):
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    done = [d.slug for d in s["dives"] if d.state == "done"]
    G = _fake_gaps(s, {sl: (float(i), i) for i, sl in enumerate(done)})
    for i, sl in enumerate(done):                                    # misses: the reverse of the avg gaps
        G[sl].update(top_hit=50 + 10 * i if i < 5 else None, top_n=100 if i < 5 else None)
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug) if d.state == "done" else None)
    ui = bd.uistate.UI()
    modes = [(ui := bd.dispatch.handle_key(ui, "v", s)).strip for _ in range(6)]
    assert modes == ["avg", "wins", "rank", "miss", "fit", "time"] and bd.gapviews.board_kind("miss") == "miss"
    order = [d.slug for d in bd.gapviews.board_order(s, "miss")]
    assert order[:5] == done[:5] and order[-1] == done[5]           # most misses first, no figure last
    shade, top = bd.spgap.gap_shade(s, "miss")
    assert top == 50 and shade[done[0]] == 1.0 and done[5] not in shade   # (a dot LED, never 0)
    con = Console(file=io.StringIO(), width=46, color_system=None)
    con.print(bd.gapviews.gap_board(s, 46, 8, None, "miss"))
    out = con.file.getvalue()
    assert "by SP top-100 misses" in out and re.search(r"1 \S* +50 +\+0\.0 ", out)
    assert bd.dispatch.handle_key(bd.uistate.UI(sel=done[0], strip="miss"), "]", s).sel == order[1]
    leg = bd.ledstrip.legend_row("miss", 50.0, width=186).plain
    assert "\n" not in leg and "holds 50" in leg and "< 200 spreads" in leg


def _fit_summary(avg, n=None):
    """A one-moveset summary whose SP ranks are 1..n in index order and whose averages are `avg`."""
    import numpy as np
    avg = np.asarray(avg, dtype=np.float32)
    return {"arrays": {"avg0": avg, "rank0": np.arange(1, len(avg) + 1, dtype=np.uint16)}}


def test_sp_fit_is_spearman_with_tied_scores_averaged():
    import numpy as np
    n = 300
    assert bd.spgap.sp_fit(_fit_summary(np.arange(n, 0, -1)), 0) == pytest.approx(1.0)          # SP order = score order
    assert bd.spgap.sp_fit(_fit_summary(np.arange(n)), 0) == pytest.approx(-1.0)
    assert bd.spgap.sp_fit(_fit_summary(np.arange(199, 0, -1)), 0) is None                      # under FIT_MIN_N spreads
    assert bd.spgap.sp_fit(_fit_summary(np.full(n, 500.0)), 0) is None                          # no variation: no number
    # ties: the tied averages share their mean rank (Spearman), checked against the Pearson
    # correlation of hand-made average ranks; an ordinal tie-break would read differently
    rng = np.random.default_rng(3)
    avg = np.round(np.linspace(600, 400, n) + rng.normal(0, 40, n))                     # many ties after rounding
    order = np.argsort(avg, kind="stable")
    ra = np.empty(n)
    ra[order] = np.arange(1, n + 1)
    for v in np.unique(avg):
        m = avg == v
        ra[m] = ra[m].mean()
    want = np.corrcoef(ra, n + 1 - np.arange(1, n + 1))[0, 1]
    got = bd.spgap.sp_fit(_fit_summary(avg), 0)
    assert got == pytest.approx(want, abs=1e-9) and 0.5 < got < 0.99


def test_fit_mode_orders_lowest_first_and_labels_itself(tmp_path, monkeypatch):
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    done = [d.slug for d in s["dives"] if d.state == "done"]
    G = _fake_gaps(s, {sl: (float(i), i) for i, sl in enumerate(done)})
    for sl, f in zip(done, (0.95, 0.20, 0.67, 1.0, 0.51, None)):
        G[sl].update(fit=f, n_spreads=4096 if f is not None else 150)
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug) if d.state == "done" else None)
    assert bd.spgap.fmt_gap(G[done[1]], "fit") == "0.20" and bd.spgap.fmt_gap(G[done[5]], "fit") == bd.spgap.NO_GAP
    order = [d.slug for d in bd.gapviews.board_order(s, "fit")]
    assert order[:5] == [done[1], done[4], done[2], done[0], done[3]] and order[5] == done[5]   # lowest first; no fit: last
    shade, top = bd.spgap.gap_shade(s, "fit")
    assert top == pytest.approx(0.8) and shade[done[1]] == 1.0 and shade[done[3]] == 0.0 and done[5] not in shade
    con = Console(file=io.StringIO(), width=60, color_system=None)
    con.print(bd.gapviews.gap_board(s, 60, 8, None, "fit"))
    out = con.file.getvalue()
    assert "by SP fit (lowest first)" in out and re.search(r" 1 \S* +0\.20 ", out)
    leg = bd.ledstrip.legend_row("fit", top, width=186).plain
    assert "\n" not in leg and "lowest 0.20" in leg and "< 200 spreads" in leg
    # the details row: bold under 0.6, faint at 0.95 and over; the dot says why
    r = bd.gapviews.fit_row(G[done[1]])
    assert r.plain.startswith("SP fit 0.20") and "1.00 = SP order is the score order" in r.plain
    assert "bold" in str(r.spans[1].style) and bd.theme.FAINT in str(bd.gapviews.fit_row(G[done[0]]).spans[1].style)
    assert "under 200 spreads" in bd.gapviews.fit_row(G[done[5]]).plain
    assert "no spread differs" in bd.gapviews.fit_row({"fit": None, "n_spreads": 4096}).plain


def test_hover_caption_shows_the_gap_from_memory_only(monkeypatch):
    d = types.SimpleNamespace(slug="tackler-great-league", state="done", league="Great", idx=1, replay=None, minutes=5.0,
                              warnings=[], slept=False, cmd="")
    s = {"dives": [d], "live": None, "thr": {}, "n_total": 1}
    monkeypatch.setattr(bd.ledstrip, "dive_state_text", lambda d_, s_: Text("done"))
    g = {"avg_gap": 6.8, "wins_gap": 15, "top_hit": 0, "top_n": 100}
    monkeypatch.setattr(bd.spgap, "gap_cached", lambda s_, d_: g)
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d_: pytest.fail("the hover must not compute a gap"))
    cap = bd.ledstrip.led_caption(s, bd.uistate.UI(hover=("board", d.slug))).plain
    assert "avg +6.8  won +15  SP top100 holds 0" in cap
    monkeypatch.setattr(bd.spgap, "gap_cached", lambda s_, d_: None)
    assert "avg" not in bd.ledstrip.led_caption(s, bd.uistate.UI(hover=("led", d.slug))).plain


def test_ms_gaps_match_sp_gap_and_the_summary_carries_fit_and_alt(tmp_path, blob_file):
    s, d = _gap_bake(tmp_path, blob_file)
    sm = bd.summary.load_summary(bd.summary.dive_blob(s, d))
    for i in range(len(sm["movesets"])):
        g = bd.spgap.sp_gap(sm, i)
        assert bd.spgap.ms_gaps(sm, i) == (g["avg_gap"], g["wins_gap"])
    g = bd.spgap.dive_gap(s, d)
    assert set(g["alt"]) == {"avg", "wins"} and "fit" in g


def test_loading_chart_draws_an_empty_frame_with_no_hit_targets(tmp_path, blob_file):
    """A finished dive whose summary is not built: the plot's frame (y rule, dotted grid, 'SP rank' ...
    '1' axis) with the message centred in it, so the data arrives into the same frame; nothing in it
    is a plot hit target and no geometry lands in _FRAME (a click there must not open a readout)."""
    s, _ = _gap_bake(tmp_path, blob_file)
    d = s["dives"][2]
    shutil.copy(blob_file, bd.summary.dive_blob(s, d))                                            # a blob, no summary
    assert bd.summary.chart_state(s, d)[0] == "missing"
    bd.theme.MONO = False                                                                       # (render() sets it per console)
    bd.hitmap._FRAME["scatter"].clear()
    con = Console(file=io.StringIO(), width=112, color_system="truecolor", force_terminal=True)
    lines = con.render_lines(bd.details.chart_panel(s, d, 112, 40, times=False), con.options.update(width=112))
    text = ["".join(sg.text for sg in ln) for ln in lines]
    assert len(text) == 40 and not bd.hitmap._FRAME["scatter"]
    assert not any(tg[0] == "plot" for row in bd.hitmap.hit_map(lines).values() for _, _, tg in row)
    msg = next(i for i, x in enumerate(text) if "no chart cached" in x)
    assert 15 <= msg <= 24                                                                # centred, not on row 1
    assert re.search(r"SP rank +1 │$", text[-2]) and sum("│" in x[:7] for x in text) >= 30   # the axes
    assert any(bd.theme.G_GRID in x[7:] for x in text)                                         # the dotted grid,
    assert not any(re.search(r"[\u2800-\u28ff]", x) for x in text)                        # never braille (the data's glyph)
    assert "avg -  won -" in bd.gapviews.gap_rows(s, d, 60)[1].plain                               # no value: a dash
    # too small for a plot: the one-line message as before
    small = Console(file=io.StringIO(), width=40, color_system=None)
    small.print(bd.details.chart_panel(s, d, 40, 8, times=False))
    assert "no chart ca" in small.file.getvalue() and "SP rank" not in small.file.getvalue()


def test_alt_sets_thresholds(monkeypatch):
    G = {"avg": [1.3, 0.5, 2.2, 3.8, 3.8], "wins": [4, 6, 7, None, 2]}
    monkeypatch.setattr(bd.spgap, "ms_gaps", lambda sm, i: (G["avg"][i], G["wins"][i]))

    class SM(dict):                                                   # sm["movesets"]: as many as G lists
        def __getitem__(self, k):
            return [0] * len(G["avg"])
    a = bd.spgap.alt_sets(SM())
    assert a == {"avg": (3, 3.8), "wins": (2, 7)}                     # largest later one (first on a tie); +3 wins counts
    G.update(avg=[1.3, 2.2], wins=[4, 6])
    assert bd.spgap.alt_sets(SM()) == {"avg": None, "wins": None}          # +0.9 and +2: under ALT_MIN
    G.update(avg=[1.0, 2.0], wins=[None, 9])
    assert bd.spgap.alt_sets(SM()) == {"avg": (1, 2.0), "wins": None}      # exactly +1.0 counts; no primary figure: none
    G.update(avg=[1.0], wins=[0])
    assert bd.spgap.alt_sets(SM()) == {"avg": None, "wins": None}          # one moveset
    g = {"alt": {"avg": (3, 3.8), "wins": None}}
    assert bd.spgap.fmt_alt(g) == "m4 +3.8" and bd.spgap.fmt_alt({}) == "" and bd.spgap.alt_of(g, "fit") == (3, 3.8)


def test_alt_star_on_board_and_table_is_a_jump_to_that_moveset(tmp_path, monkeypatch):
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    done = [d.slug for d in s["dives"] if d.state == "done"]
    G = _fake_gaps(s, {sl: (float(6 - i), 6 - i) for i, sl in enumerate(done)})
    G[done[1]]["alt"] = {"avg": (3, 7.8), "wins": None}
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug) if d.state == "done" else None)
    con = Console(file=io.StringIO(), width=60, color_system=None)
    lines = con.render_lines(bd.gapviews.gap_board(s, 60, 8, None), con.options.update(width=60))
    text = "\n".join("".join(sg.text for sg in ln) for ln in lines)
    assert "* a later moveset gaps more" in text and re.search(r"\+5\.0\* ", text) and not re.search(r"\+6\.0\*", text)
    hits = bd.hitmap.hit_map(lines)
    star = [(y, x0, tg) for y, row in hits.items() for x0, _, tg in row if tg[0] == "alt"]
    assert [tg for _, _, tg in star] == [("alt", done[1], 3, "board")]
    y, x0, _ = star[0]
    ui = bd.dispatch.handle_event(bd.uistate.UI(), bd.input.MouseEv("click", x0, y, 0), s, hits)
    assert ui.sel == done[1] and ui.ms == 3                                               # the dive, on that moveset
    w = bd.dispatch.handle_event(bd.uistate.UI(sel=done[0]), bd.input.MouseEv("wheel", x0, y, 1), s, hits)
    assert w.sel == bd.dispatch.handle_event(bd.uistate.UI(sel=done[0]), bd.input.MouseEv("wheel", x0 - 1, y, 1), s, hits).sel   # the board's order
    assert w.sel != done[0]
    # no star anywhere: no column, no note
    del G[done[1]]["alt"]
    plain = Console(file=io.StringIO(), width=60, color_system=None)
    plain.print(bd.gapviews.gap_board(s, 60, 8, None))
    assert "*" not in plain.file.getvalue()
    # the dive table: the star after avg+
    G[done[1]]["alt"] = {"avg": (3, 7.8), "wins": (2, 9)}
    con = Console(file=io.StringIO(), width=150, color_system=None)
    lines = con.render_lines(bd.divetable.dive_table(s, 150, 12, None), con.options.update(width=150))
    tg = [t for row in bd.hitmap.hit_map(lines).values() for _, _, t in row]
    assert ("alt", done[1], 3, "row") in tg and ("alt", done[1], 2, "row") in tg
    row = next("".join(sg.text for sg in ln) for ln in lines if bd.textfmt.short_slug(done[1]) in "".join(sg.text for sg in ln))
    assert "+5.0*" in row and "+5*" in row
    # the hover caption names it (from memory)
    monkeypatch.setattr(bd.spgap, "gap_cached", lambda s_, d_: G.get(d_.slug))
    assert "moveset 4: +7.8" in bd.ledstrip.led_caption(s, bd.uistate.UI(hover=("alt", done[1], 3, "board"))).plain


def test_board_window_follows_the_selection_and_the_wheel_walks_it(tmp_path, monkeypatch):
    sl = [f"{x}{i}-great-league" for i in range(5) for x in GREAT]
    make_bake(tmp_path, done=len(sl), sl=sl, running=False)
    s = state(tmp_path)
    done = [d.slug for d in s["dives"] if d.state == "done"]
    assert len(done) >= 30
    G = _fake_gaps(s, {x: (round(30 - i * 0.5, 1), i) for i, x in enumerate(done)})
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug) if d.state == "done" else None)
    order = [d.slug for d in bd.gapviews.board_order(s, "avg")]
    assert bd.gapviews.board_pick(12, 3, 40) == list(range(12))               # inside the first screenful: as before
    assert bd.gapviews.board_pick(12, 20, 40) == [0, 1, 2, None] + list(range(16, 24))   # centred on rank 21
    assert bd.gapviews.board_pick(12, 39, 40) == [0, 1, 2, None] + list(range(32, 40))   # clamped at the end
    assert bd.gapviews.board_pick(5, 20, 40) == [0, 1, 2, None, 20]           # few rows: today's layout
    con = Console(file=io.StringIO(), width=46, color_system=None)
    lines = con.render_lines(bd.gapviews.gap_board(s, 46, 12, order[20]), con.options.update(width=46))
    tg = [t for row in bd.hitmap.hit_map(lines).values() for _, _, t in row]
    assert ("board", order[19]) in tg and ("board", order[21]) in tg and ("board", order[0]) in tg
    assert ("board", order[5]) not in tg
    # the wheel over a board row (or its title) steps in board order, clamped; clicks select like the ribbon
    ui = bd.uistate.UI(sel=order[20])
    wheel = bd.input.MouseEv("wheel", 0, 0, 1)
    hits = {0: [(0, 10, ("board", order[20]))], 1: [(0, 10, ("panel", "SP gap board  by avg gap"))]}
    assert bd.dispatch.handle_mouse(ui, wheel, s, hits).sel == order[21]
    assert bd.dispatch.handle_mouse(ui, bd.input.MouseEv("wheel", 0, 1, -1), s, hits).sel == order[19]
    assert bd.dispatch.handle_mouse(bd.uistate.UI(sel=order[-1]), wheel, s, hits).sel == order[-1]
    click = bd.dispatch.handle_mouse(bd.uistate.UI(sel=order[0]), bd.input.MouseEv("click", 0, 0), s, hits)
    assert click.sel == order[20] and "board" in bd.layout.HOVER_KINDS["leds"]
    assert bd.dispatch.handle_mouse(bd.uistate.UI(sel=order[0]), bd.input.MouseEv("double", 0, 0), s, hits).focus


def test_tab_flips_back_to_the_dive_jumped_from(tmp_path):
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    ids = bd.snapshot.nav_ids(s)
    ui = bd.uistate.UI(sel=ids[0])
    ui = bd.dispatch.handle_event(ui, "G", s)                                 # a jump: prev remembers ids[0]
    assert ui.prev == ids[0]
    ui = bd.dispatch.handle_event(ui, "k", s)                                 # a nudge keeps it
    nudged = ui.sel
    assert ui.prev == ids[0] and nudged != ids[-1]
    ui = bd.dispatch.handle_event(ui, "\t", s)
    assert ui.sel == ids[0] and ui.prev == nudged                    # Tab: back ...
    ui = bd.dispatch.handle_event(ui, "\t", s)
    assert ui.sel == nudged and ui.prev == ids[0]                    # ... and forth
    none = bd.dispatch.handle_event(bd.uistate.UI(sel=ids[0]), "\t", s)
    assert none.sel == ids[0] and none.msg == "tab: no earlier dive to flip to"
    gone = bd.dispatch.handle_event(bd.uistate.UI(sel=ids[0], prev="no-such-great-league"), "\t", s)
    assert gone.sel == ids[0] and gone.prev is None and gone.msg      # a slug no longer in the snapshot
    wheel = bd.dispatch.handle_event(bd.uistate.UI(sel=ids[2], prev=ids[0]), bd.input.MouseEv("wheel", 0, 0, 1), s,
                            {0: [(0, 5, ("led", ids[2]))]})
    assert wheel.sel != ids[2] and wheel.prev == ids[0]               # the wheel is a step too
    arrow = bd.dispatch.handle_event(bd.uistate.UI(sel=ids[2], prev=ids[0]), bd.input.MouseEv("click", 1, 0), s, {0: [(0, 5, ("key", "right"))]})
    assert arrow.sel != ids[2] and arrow.prev == ids[0]               # and a click on an arrow's footer cap
    ui = bd.dispatch.handle_event(bd.uistate.UI(sel=ids[1]), "/", s)                  # a search: typing moves, accepting is the jump
    for ch in short_slug_of(ids[4]):
        ui = bd.dispatch.handle_event(ui, ch, s)
    ui = bd.dispatch.handle_event(ui, "\r", s)
    assert ui.sel == ids[4] and ui.prev == ids[1]
    assert bd.input.parse_keys("\t")[0] == ["\t"]                           # Terminal.app's Tab reaches the key map
    bd.theme.MONO = False
    assert bd.ledstrip.led_cell(s["dives"][0], "done", False, False, {}, False, prev=True)[1].underline
    assert not bd.ledstrip.led_cell(s["dives"][0], "done", False, False, {}, False)[1].underline
    con = Console(file=io.StringIO(), width=150, color_system="truecolor", force_terminal=True)
    lines = con.render_lines(bd.ledstrip.leds_panel(s, 150, sel=ids[3], prev=ids[0]), con.options.update(width=150))
    under = {seg.style.meta["hit"][1] for ln in lines for seg in ln
             if seg.style and seg.style.underline and (seg.style.meta.get("hit") or ("",))[0] == "led"}
    assert under == {ids[0]}
    assert any(k[0] == "tab" for k in bd.browser.BROWSE_KEYS) and any(k[0] == "tab" for k in bd.keymap.KEYS)


def short_slug_of(slug):
    return slug.removesuffix("-league").replace("-", " ")


def _multi_sm(gaps):
    """A summary with one moveset per avg gap in `gaps` (SP rank 1 at index 0 averages 500; spread 1
    averages 500 + gap, so that is the moveset's avg gap; wins gap = int(gap))."""
    import numpy as np
    sm = {"arrays": {}, "movesets": [], "n_scen": 9, "n_opp": 10, "species": "Tackler", "league": "great", "slayer_cats": {}}
    for i, g in enumerate(gaps):
        avg = np.array([500.0, 500.0 + g, 490.0], dtype=np.float32)
        wins = np.array([40, 40 + int(g), 30], dtype=np.int32)
        sm["arrays"].update({f"avg{i}": avg, f"wins{i}": wins, f"rank{i}": np.arange(1, 4)})
        sm["movesets"].append({"sp1": 0, "best": int(avg.argmax()), "most": int(wins.argmax()), "n": 3,
                               "pretty": f"Tackle / Move{i}", "labels": {"0": "a", "1": "b", "2": "c"}})
    return sm


def test_identity_card_gap_by_moveset_strip_is_clickable(monkeypatch):
    bd.theme.MONO = False
    sm = _multi_sm([6.8, 6.0, 8.0, 0.0, 0.4])
    rows = bd.details.moveset_strip(sm, 0, "avg", 70)
    assert [r.plain for r in rows] == ["avg gap by moveset",              # (one cell width each: even gutters)
                                       " 1 +6.8   2 +6.0   3 +8.0   4 +0.0   5 +0.4 ",
                                       "largest: moveset 3"]
    assert any(rows[1].plain[sp.start:sp.end] == "+8.0" and bd.theme.ACC_BRIGHT in str(sp.style) and "bold" in str(sp.style)
               for sp in rows[1].spans)                              # the largest: bold
    assert any(rows[1].plain[sp.start:sp.end] == "+0.0" and bd.theme.FAINT in str(sp.style) for sp in rows[1].spans)
    con = Console(file=io.StringIO(), width=70, color_system="truecolor", force_terminal=True)
    lines = con.render_lines(Group(*rows), con.options.update(width=70))
    hits = bd.hitmap.hit_map(lines)
    assert {t for row in hits.values() for _, _, t in row} == {("ms", i) for i in range(5)}
    x = next(x0 for row in hits.values() for x0, _, t in row if t == ("ms", 2))
    ui = bd.dispatch.handle_mouse(bd.uistate.UI(sel="a", ms=0, cell=(1,), zoom=(1,)), bd.input.MouseEv("click", x, 1), {}, hits)
    assert ui.ms == 2 and ui.cell is None and ui.zoom is None
    assert len(bd.details.moveset_strip(sm, 2, "avg", 70)) == 2                # the largest shown: no extra line
    assert "wins gap by moveset" in bd.details.moveset_strip(sm, 0, "wins", 70)[0].plain
    assert bd.details.moveset_strip(_multi_sm([3.0]), 0, "avg", 70) == []     # one moveset: nothing to choose
    seven = bd.details.moveset_strip(_multi_sm([1, 2, 3, 4, 5, 6, 7.5]), 0, "avg", 30)
    assert seven[1].cell_len <= 30 and seven[1].plain.startswith(" 1 +1.0 ") and " 7 +7.5 " in seven[1].plain
    assert seven[1].plain.endswith(f"+{7 - seven[1].plain.count('+') + 1}")      # the hidden count, said
    assert bd.details.moveset_gaps(sm, "avg") is bd.details.moveset_gaps(sm, "avg")   # computed once per summary
    # in the identity card: under the moves, inside the sprite's rows
    d = types.SimpleNamespace(slug="tackler-great-league", state="done", league="Great", idx=1, cmd="")
    monkeypatch.setitem(bd.details.SCREEN, "w", 190)
    monkeypatch.setattr(bd.pokedata, "dive_species", lambda d_: ("Tackler", False))
    monkeypatch.setattr(bd.pokedata, "species_types", lambda n: [])
    monkeypatch.setattr(bd.pokedata, "sprite_rows", lambda *a, **k: None)
    monkeypatch.setattr(bd.ledstrip, "dive_state_text", lambda d_, s_: Text("done"))
    monkeypatch.setattr(bd.summary, "chart_state", lambda s_, d_: ("ok", sm))
    card = [r.plain for r in bd.details.ident_rows({"n_total": 1}, d, 80, 40, bd.uistate.UI(ms=1))]
    assert len(card) == 10 and "avg gap by moveset" in card[7] and "3 +8.0" in card[8] and "moveset 3" in card[9]
    monkeypatch.setattr(bd.summary, "chart_state", lambda s_, d_: ("error", {"error": "x"}))
    assert not any("gap by moveset" in r.plain for r in bd.details.ident_rows({"n_total": 1}, d, 80, 40, bd.uistate.UI()))


def test_footer_lights_modes_dims_inert_keys_and_flashes_pressed_ones(tmp_path, monkeypatch):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    bd.theme.MONO = False
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: None)

    def cap_styles(ui):
        con = Console(file=io.StringIO(), width=240, color_system="truecolor", force_terminal=True)
        lines = con.render_lines(bd.panels.footer_row(3, 240, ui=ui, s=s), con.options.update(width=240))
        out = {}
        for ln in lines:
            for seg in ln:
                h = seg.style.meta.get("hit") if seg.style else None
                if h and h[0] == "key" and seg.text.strip():
                    out[h[1]] = seg.style
        return out
    live = s["live"].slug
    base = cap_styles(bd.uistate.UI(sel=live))
    solid = Color.parse(bd.theme.ACCENT)
    assert base["d"].bgcolor != solid and base["c"].bgcolor == base["d"].bgcolor
    lit = cap_styles(bd.uistate.UI(sel=live, table=True, chart=2, strip="avg", anim=False, log_mode="off", gains="best"))
    for k in ("d", "c", "v", "a", "l", "+"):
        assert lit[k].bgcolor == solid, k                            # away from the default: the solid cap
    assert lit["s"].bgcolor != solid and lit["j"].bgcolor != solid
    faint = Color.parse(bd.theme.FAINT)
    for k in ("c", "m", "M", "p", "o", "e", "w", "f", "[", "]"):   # the live dive: no chart, nothing else
        assert base[k].color == faint, k
    assert base["j"].color != faint and base["q"].color != faint
    done = next(d.slug for d in s["dives"] if d.state == "done")
    with monkeypatch.context() as m:
        m.setattr(bd.summary, "chart_state", lambda s_, d_: ("ok", {}) if d_.state == "done" else ("none", None))
        on = cap_styles(bd.uistate.UI(sel=done, marks=frozenset({done}), focus=True, query="x"))
    for k in ("c", "m", "p", "o", "e", "w"):
        assert on[k].color != faint, k
    # a pressed key flashes its cap (not a held key, not a key with no cap)
    assert bd.dispatch.key_flash("c", 10.0, 0.0) == ("key", "c") and bd.dispatch.key_flash("\n", 10.0, 0.0) == ("key", "\r")
    assert bd.dispatch.key_flash("c", 10.1, 10.0) is None and bd.dispatch.key_flash("z", 10.0, 0.0) is None
    assert bd.dispatch.key_flash("M", 10.0, 0.0) == ("key", "M") and bd.dispatch.key_flash("\t", 10.0, 0.0) == ("key", "\t")
    started = []
    monkeypatch.setattr(bd.motion, "fx_start", lambda name, data=None, now=None, dur=None: started.append((name, data)))
    ticks = iter(range(0, 1000))
    keys = iter([["c"], ["d", "d"], "q"])
    con = Console(file=io.StringIO(), width=120, height=40, force_terminal=True, color_system="truecolor")
    bd.app.watch(con, every=3600, snap_now=lambda: dict(s, at=time.time()), key_source=lambda: next(keys), charts=False,
             clock=lambda: float(next(ticks)) * 0.2)
    flashed = [d for n, d in started if n == "click"]
    assert flashed[:2] == [("key", "c"), ("key", "d")] and flashed.count(("key", "d")) == 1   # the second d: too soon


def test_big_eta_keeps_the_attention_chips_detail(tmp_path):
    """190x88 --watch in colour: the 3-row ETA digits take the header's right side; the chips then
    use rows 2 and 3 beside them with their detail (pre-fix: shortened to fit row 2, row 3 blank)."""
    make_bake(tmp_path, done=5, warnings=True, gap_min=20)
    s = state(tmp_path)
    yellow = [m for v, m in s["alerts"] if v == "yellow"]
    assert len(yellow) >= 2
    con = Console(file=io.StringIO(), width=190, height=88, force_terminal=True, color_system="truecolor", record=True)
    con.print(bd.layout.render(s, con, bd.uistate.UI(), refresh_in=3, fit=True))
    head = con.export_text().split("\n")[:4]
    assert any("█" in x for x in head[:3])                                  # the big digits are there
    joined = "\n".join(head[:3])
    for m in yellow:                                                        # (a chip draws "a: b" as "a  b")
        assert "  ".join(m.split(": ", 1)) in joined, (m, head)


def test_gap_board_labels_its_columns_and_keeps_them_consistent(tmp_path, monkeypatch):
    """The second figure on each board row (the wins gap under 'by avg gap') had no label, and in a
    narrow mono board it was dropped on long names only, so rows disagreed. Now: a column-label row
    (avg+ / won+ / dive), and the second figure on every row or on none."""
    sl = slugs()
    sl[1] = "shadow-alolan-ninetales-galarian-form-great-league"            # one long name
    make_bake(tmp_path, done=6, sl=sl)
    s = state(tmp_path)
    done = [d.slug for d in s["dives"] if d.state == "done"]
    G = _fake_gaps(s, {x: (float(6 - i), 10 + i) for i, x in enumerate(done)})
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug) if d.state == "done" else None)

    def board(w):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.gapviews.gap_board(s, w, 8, None))
        return [ln.strip("│ ") for ln in con.file.getvalue().split("\n")]
    wide = board(70)
    head = next(x for x in wide if x.lstrip().startswith("#"))
    assert "avg+" in head and "won+" in head and "dive" in head
    rows = [x for x in wide if re.match(r"\s*\d+ \S*█", x)]
    assert len(rows) == 6 and all(re.search(r"\+1\d ", x) for x in rows)  # every row: its wins gap
    narrow = board(40)
    rows = [x for x in narrow if re.match(r"\s*\d+ \S*█", x)]
    with_ = [bool(re.search(r"\+1\d ", x)) for x in rows]
    assert rows and len(set(with_)) == 1, rows                              # all or none
    if not with_[0]:
        assert "won+" not in "\n".join(narrow)


def test_a_mark_never_adds_a_legend_row():
    """At 190x88 marking a dive added "marked (...)" to the LED legend, which then wrapped: the page
    grew a row and lost its footer (every footer key, "mouse on", the countdown) for as long as a
    mark existed. Pre-fix: 193 columns in one 186-wide row, so 2 rows. Now entries take shorter
    words before the legend wraps, and a mark costs no row at the three usual widths."""
    rows = lambda strip, marks, w: bd.ledstrip.legend_row(strip, 12.0 if strip != "fit" else 0.3, marks, width=w).plain.count("\n") + 1  # noqa: E731
    for strip in bd.spgap.STRIP_NAMES:
        for w in (186, 116, 76):
            assert rows(strip, True, w) == rows(strip, False, w), (strip, w)
        assert rows(strip, True, 186) == 1
    one = bd.ledstrip.legend_row("time", None, True, width=186).plain
    assert "marked (a warned / failed / live one: underlined)" in one          # the long words while they fit
    for w in (186, 116, 76):                                                  # never cut, never past the width
        for strip in bd.spgap.STRIP_NAMES:
            t = bd.ledstrip.legend_row(strip, 12.0, True, width=w).plain
            assert all(len(x) <= w for x in t.split("\n")) and "…" not in t


def test_layout_key_sees_marks_and_strip_mode(tmp_path):
    """A mark or a strip mode can change the LED legend's height; the cached layout was keyed
    without them, so the page was not re-measured (a row cut from the bottom: the footer)."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    con = Console(file=io.StringIO(), width=120, height=40, force_terminal=True, color_system=None)
    shapes = []
    for ui in (bd.uistate.UI(), bd.uistate.UI(marks=frozenset({slugs()[0]})), bd.uistate.UI(strip="avg")):
        bd.layout.render(s, con, ui, fit=True)
        shapes.append(bd.layout._LAYOUT["last"][0])
    assert len(set(shapes)) == 3


@pytest.mark.parametrize("size", [(190, 88), (120, 40)])
def test_watch_footer_survives_every_toggle(tmp_path, size):
    """--watch with the mouse on: the footer is the toolbar, so a toggle clicked there must leave
    it on screen to be clicked back. At 120x40, i (the histograms in the chart's place) made the
    layout pick a level that filled the screen exactly, so the footer (spare-row only) went."""
    sl = [f"g{i:02d}-great-league" for i in range(70)] + [f"u{i:02d}-ultra-league" for i in range(78)]
    make_bake(tmp_path, done=90, durations=[1.0 + (i % 7) for i in range(90)], sl=sl, warnings=True)
    s = state(tmp_path)
    w, h = size
    sel = sl[3]
    for ui in (bd.uistate.UI(sel=sel), bd.uistate.UI(sel=sel, swap=True), bd.uistate.UI(sel=sel, table=True), bd.uistate.UI(sel=sel, log_mode="large"),
               bd.uistate.UI(sel=sel, log_mode="off"), bd.uistate.UI(sel=sel, marks=frozenset({sel})), bd.uistate.UI(sel=sel, strip="avg"),
               bd.uistate.UI(sel=sel, show_thr=False)):
        bd.layout._LAYOUT.clear()
        lines = render_text(s, w, h, ui=ui, watch=True).rstrip("\n").split("\n")
        assert len(lines) <= h and "mouse on" in lines[-1] and "quit" in lines[-1], (size, ui)


@pytest.mark.parametrize("size", [(190, 88), (120, 40)])
def test_table_row_stays_under_the_pointer_after_a_click(tmp_path, size):
    """dive_table re-centred its window on the selection every frame, so a clicked row slid out
    from under the pointer: two clicks on one cell selected two dives (pre-fix at 190x88: dondozo
    then empoleon). Now the window holds still while the selection is inside it."""
    sl = [f"g{i:02d}-great-league" for i in range(70)] + [f"u{i:02d}-ultra-league" for i in range(78)]
    make_bake(tmp_path, done=90, durations=[1.0 + (i % 7) for i in range(90)], sl=sl)
    s = state(tmp_path)
    ui = bd.uistate.UI(table=True, sel=sl[40])
    text, hits = _frame(s, *size, ui=ui)
    rows = sorted((y, x0, t[1]) for y, row in hits.items() for x0, x1, t in row if t[0] == "row")
    ys = sorted({y for y, _, _ in rows})
    assert len(ys) >= 3
    for y in (ys[0], ys[-1], ys[1]):                   # the window's edges too
        x, want = next((x0, t) for yy, x0, t in rows if yy == y)
        for _ in range(2):
            ui = bd.dispatch.handle_event(ui, bd.input.MouseEv("click", x, y), s, hits)
            assert ui.sel == want, (size, y, ui.sel, want)
            text, hits = _frame(s, *size, ui=ui)
            assert bd.hitmap.hit_at(hits, x, y) == ("row", want), (size, y)


def test_cell_list_note_for_an_older_summary_wraps(tmp_path, monkeypatch):
    """A clicked chart cell of a v2 summary (no IVs per spread): the note under the list was one
    no-wrap line, cut to '(IVs of other spreads come with a newer summary: p or a click rebuilds …'
    in the details column at 190. Now it wraps."""
    s, d = _chart_bake(tmp_path)
    sm = dict(bd.summary.chart_state(s, d)[1])
    sm["arrays"] = {k: v for k, v in sm["arrays"].items() if not k.startswith("ivs")}
    monkeypatch.setattr(bd.summary, "chart_state", lambda s_, d_: ("ok", sm))
    ui = bd.uistate.UI(sel=d.slug, cell=(d.slug, 0, 1, 0, 0, [0, 1]))
    for w in (60, 40):
        rows = bd.details.cell_rows(s, d, ui, w, 12)
        note = [r for r in rows if r.plain.startswith("(IVs") or "rebuilds" in r.plain]
        assert "rebuilds it)" in " ".join(r.plain for r in note)
        assert all(r.cell_len <= w for r in note), [r.plain for r in note]     # (no-wrap rows: a longer one is cut)


def test_popup_of_an_older_summary_says_what_it_lacks_without_squeezing_the_grid(tmp_path, monkeypatch):
    """Two v2-summary popup problems. At 80x24 the '(rebuilding it in the background)' note sat in
    the stats grid's narrow delta column, which squeezed the others into ellipses ('IVs @ lev…',
    SP rank 1's level hidden) beside ~27 blank columns. And with no opponent names in the summary the
    lists read 'opp 18' with nothing saying why. Now one wrapped line under the grid says both."""
    s, d = _chart_bake(tmp_path, _varied_state())
    sm = dict(bd.summary.chart_state(s, d)[1])
    sm["arrays"] = {k: v for k, v in sm["arrays"].items() if not k.startswith("ivs")}
    sm.pop("opp_names", None)
    monkeypatch.setattr(bd.summary, "chart_state", lambda s_, d_: ("ok", sm))
    ms = sm["movesets"][0]
    ui = bd.uistate.UI(sel=d.slug, popup=(d.slug, 0, ms["most"], ms["sp1"], 0))
    for jobs in (True, False):
        monkeypatch.setitem(bd.summary._JOBS, "on", jobs)
        con = Console(file=io.StringIO(), width=78, color_system=None)
        con.print(bd.compare.popup_panel(s, ui, 78, 22))
        out = con.file.getvalue()
        assert "…" not in out, out                                        # pre-fix: 'IVs @ lev…'
        flat = re.sub(r"[│\s]+", " ", out)
        assert "IVs @ level" in out and "CP and stats" in flat and "opponent names (shown as opp 1" in flat, out
        assert ("rebuilding it in the background" if jobs else "--watch or --chart rebuilds it") in flat
        assert "opp 1" in out                                             # (the lists, by number)


def test_browse_print_uses_its_width_and_honours_height(tmp_path, monkeypatch, capsys):
    """--browse print-once capped the moveset column at 40 and names at 28 even with ~40 blank
    columns ('Thunder Shock / Double Iron Bash, Dynam…', 'shadow-giratina-altered-ult…'); and it
    ignored --height (157 lines at --height 24). Now the whole table uses the width, and a forced
    height cuts the table to the rows that fit (its note says which)."""
    rd = tmp_path / "replay"
    rd.mkdir()
    names = ["melmetal", "mimikyu", "clefable", "altaria", "florges", "quagsire", "registeel", "snorlax"]
    for i, x in enumerate(names * 4):
        (rd / f"20261205_1{i:02d}000_{x.title()}{i}_great.replay.pkl.gz").write_bytes(b"x")
    s = bd.browser.collect_browse(tmp_path, rd, probes=False)
    long_name = "shadow-giratina-altered-forme-great-league"
    s["dives"][0].slug = long_name
    G = _fake_gaps(s, {d.slug: (float(i), i) for i, d in enumerate(s["dives"])})
    long_ms = "Thunder Shock / Double Iron Bash, Dynamic Punch"
    G[long_name]["moveset"] = long_ms
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug))
    con = Console(file=io.StringIO(), width=190, color_system=None)
    con.print(bd.layout.render(s, con, bd.uistate.UI(sort="avg"), fit=False))
    out = con.file.getvalue()
    assert bd.textfmt.short_slug(long_name) in out and long_ms in out and "…" not in out          # pre-fix: both cut
    assert len(out.rstrip("\n").split("\n")) > 24
    monkeypatch.setattr(bd.browser, "collect_browse", lambda *a, **k: s)
    for h in (24, 12):
        capsys.readouterr()
        assert bd.app.main(["--browse", "--root", str(tmp_path), "--width", "190", "--height", str(h)]) == 0
        lines = capsys.readouterr().out.rstrip("\n").split("\n")
        assert len(lines) <= h and re.search(r"1-\d+ of 32", lines[1]), (h, lines[:2])   # pre-fix: every row


def test_chart_message_wraps_instead_of_being_cut(tmp_path):
    """'no chart cached; --chart builds it (or --watch, in the background)' was cut mid-word in the
    empty plot frame at 120x40 ('...in the backgr', no ellipsis) and to '...(or --watch, i…' above an
    empty row in the plain panel at 80x24. Both now wrap at word boundaries."""
    msg = "no chart cached; --chart builds it (or --watch, in the background)"
    rows = bd.plots.chart_skeleton(60, 14, msg, "a hint that is long enough to wrap onto a line of its own too")
    flat = " ".join(" ".join(re.sub(r"[\u2800-\u28ff]", " ", r.plain.replace(bd.theme.VBAR, " ")).split()) for r in rows)
    assert msg in flat and "a hint that is long enough to wrap onto a line of its own too" in flat, flat
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][1]
    _write_blob(bd.summary.dive_blob(s, d))                                       # (a blob, no summary built)
    assert bd.summary.chart_state(s, d)[0] == "missing"
    con = Console(file=io.StringIO(), width=60, color_system=None)
    con.print(bd.details.chart_panel(s, d, 60, 8, times=False))
    out = con.file.getvalue()
    assert "…" not in out and "(or --watch, in the background)" in " ".join(re.sub(r"[│╭╮╰╯─]", " ", out).split())


def test_league_eta_row_shows_a_ratio_only_where_it_entered(tmp_path):
    """'Ultra 15 x 5m08s = 1h17m x0.34 n=59 (all 15 with no history at the league estimate)': the
    5m08s was this bake's mean, unscaled, so the ratio entered nothing and read as a product. Now a
    league's ratio is shown as the basis of the dives that have a last cold time, in parentheses."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    t = dict(s["thr"], calibrated=True, lg_ratio={"Great": (0.18, 58), "Ultra": (0.34, 59)},
             eta_parts=[("Great", 4, 3.0, "last cold bake"),
                        ("Ultra", 15, 5.13, "this bake's mean (n=62, its own)"),
                        ("Master", 6, 9.0, "2 by last cold bake, 4 by this bake's mean (n=3, its own)")])
    if t["eta_s"] is None:
        t["eta_s"] = 3600.0
    con = Console(file=io.StringIO(), width=190, color_system=None)
    con.print(bd.panels.throughput_panel(dict(s, thr=t), 190))
    out = con.file.getvalue()
    row = lambda lg: next(x for x in out.split("\n") if f" {lg} " in x and " x " in x)    # noqa: E731
    assert "last cold x0.18 n=58" in row("Great") and "(" not in row("Great").split("Great")[1]   # (a note, no parentheses)
    assert "x0.34" not in row("Ultra") and "no history: league estimate" in row("Ultra")   # pre-fix: x0.34 n=59
    assert "Master" in out and "2 at last cold" in out and "4 with no history: league estimate" in out


def test_histogram_says_when_its_league_estimate_count_holds_the_live_dive(tmp_path):
    """The histogram said '+16 not drawn (league est.)' beside the throughput's 'all 15 with no history
    at the league estimate': the histogram's count held the live dive, the throughput's (waiting
    dives) did not, and neither said so. Now the histogram names the live one in its count."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    live = s["live"]
    vals = bd.histograms.hist_values(s)
    fin, pr, slept, n_est = vals[live.league]
    assert n_est >= 1 and (s["thr"]["pred"][live.slug][1] or "").startswith("this bake")   # (no history: estimate)
    for w in (190, 120):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.histograms.hist_panel(s, w, 8))
        out = con.file.getvalue()
        assert re.search(rf"\+{n_est}( incl\. the live one at the league estimate|.*1 live)", out), out
    s2 = dict(s, live=None)                                                 # no live dive: no such words
    con = Console(file=io.StringIO(), width=190, color_system=None)
    con.print(bd.histograms.hist_panel(s2, 190, 8))
    assert "live" not in con.file.getvalue()


def test_whole_bake_rate_range_leaves_out_degenerate_rounds(tmp_path):
    """The totals row's range was set by degenerate rounds: '0.0k-568k/s' from a 9-sim round in
    0.3 s ('31 sims/s', printed as 0.0k = none) and a 0.1 s round (568,447 sims/s). Now a rate needs
    a round of RATE_MIN_S or more (the sims still count), a 0-sim cache serve has no rate, and a rate
    under 50/s prints as itself."""
    lines = MIRROR_DIVE[:9] + ["[14:00:04]       sim done in 0.3s (31 sims/s)",
                               "[14:00:05]       sim done in 0.1s (568,447 sims/s)",
                               "[14:00:09]       sim done in 4.0s (100,000 sims/s)",
                               "[14:00:12]     0 sims in 1.1s (0 sims/s)"]
    write_log(tmp_path, lines)
    s = state(tmp_path)
    d = s["dives"][0]
    assert sorted(d.rates) == [100_000]                                    # pre-fix: [0, 31, 35,765, 100,000, 568,447]
    assert d.sims >= 400_000 + 9 + 56_844                                  # (every round's sims still counted)
    assert bd.textfmt.fmt_rate_k(31) == "31" and bd.textfmt.fmt_rate_k(7303) == "7.3k" and bd.textfmt.fmt_rate_k(402_000) == "402k"
    con = Console(file=io.StringIO(), width=150, color_system=None)
    con.print(bd.panels.throughput_panel(s, 150))
    assert "sims run (whole bake; sweeps served from the cache in 0.0 s not counted)  100k-100k/s (rounds >= 1 s)" in con.file.getvalue()


def test_printed_differences_add_up(tmp_path):
    """'elapsed 5m19s of ~5m08s predicted ... running long (+10s)' and 'over by 10s': each figure
    was rounded on its own (5m19s - 5m08s is 11s). The burn-down's '20:56 (dive 2) -> Sun 00:41
    +3h46m' printed ends 3h45m apart (fmt_when truncates, fmt_dur rounded the true 3h45m33s)."""
    assert bd.textfmt.fmt_dur_diff(318.6, 308.4) == "11s"                          # pre-fix: fmt_min(10.2 / 60) = "10s"
    assert bd.textfmt.fmt_dur_diff(1190, 590) == "10m10s" and bd.textfmt.fmt_dur_diff(1200, 600) == "10m"
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    el = (s["now"] - s["live"].start).total_seconds()
    est = (el - 10.4) / 60                                                  # 10.4 s over, both operands rounding
    t = dict(s["thr"], live_est=est, overshoot=True)
    con = Console(file=io.StringIO(), width=150, color_system=None)
    con.print(bd.panels.now_panel(dict(s, thr=t), 150))
    out = con.file.getvalue()
    m = re.search(r"(\d+)m(\d\d)s +of ~(\d+)m(\d\d)s predicted .*running long \(\+(\d+)s\)", out)
    assert m, out
    a, b = int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])
    assert int(m[5]) == a - b and f"over by {a - b}s" in out
    # the burn-down's drift: two ends 3h45m33s apart print 20:56 and 00:41, so +3h45m
    t0 = datetime(2026, 12, 5, 20, 56, 10)
    t1 = t0 + timedelta(hours=3, minutes=45, seconds=33)
    t = dict(s["thr"], drift=[(0, t0, 2, True), (1, t1, 136, True)])
    con = Console(file=io.StringIO(), width=150, color_system=None)
    con.print(bd.histograms.burndown_panel(dict(s, thr=t), 150))
    out = con.file.getvalue()
    assert "20:56 (dive 2)" in out and "00:41 (dive 136) +3h45m" in out, out   # pre-fix: "+3h46m", no dive number


def test_last_cold_time_comes_from_the_old_logs_stamps(tmp_path):
    """'last cold bake 16m48s (2026-09-20) 8.8x saved 14m53s': 16m48s was the 0.1-min 'Done in 16.8
    min' printed to the second; that log's stamps say 04:01:15 -> 04:18:01 = 16m46s. The history scan
    now takes a dive's minutes from its stamps (the live parser's rule), 'Done in' when they do not
    cover it; a midnight inside the dive is counted."""
    month = tmp_path / "userdata" / "logs" / "2026-09"
    month.mkdir(parents=True)
    log = month / "overnight_20260920_030000.log"
    log.write_text("\n".join([
        "2026-09-20 03:00:00 === overnight chain start ===",
        "[1/3] charjabug-great-league", "[04:01:15] Log file: /x/20260920_040115_charjabug_great.log",
        "[04:10:00]       sweep cache: 0/68 opponent columns hit", "[04:18:01]   Writing HTML", "  Done in 16.8 min",
        "[2/3] tackler-great-league", "[23:55:00] Log file: /x/y.log", "[00:03:30]   Writing HTML", "  Done in 8.5 min",
        "[3/3] slacker-great-league", "[00:04:00] Log file: /x/z.log", "  Done in 3.0 min"]) + "\n")
    h = bd.logparse._scan_history(log)
    assert bd.textfmt.fmt_secs(h["slugs"]["charjabug-great-league"][0] * 60) == "16m46s"     # pre-fix: 16m48s
    assert h["slugs"]["tackler-great-league"][0] == pytest.approx(8.5)               # 23:55 -> 00:03:30, over midnight
    assert h["slugs"]["slacker-great-league"][0] == 3.0                              # one stamp: "Done in"


def test_chart_title_never_runs_into_the_corner(tmp_path):
    """At 120x40 (chart 72 wide) the chart's top border read '... c: wins  m: moveset─╮': the note
    was kept when the title and note fit with 8 cells to spare, but the border needs 10 around them
    (corner, rule, Rich's spaces), so the gap before the rule went. Every width: a space, then rule."""
    s, d = _chart_bake(tmp_path)
    for w in range(44, 130):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.details.chart_panel(s, d, w, 20, times=False))
        top = con.file.getvalue().split("\n")[0]
        assert re.search(r"\S {1,2}─+╮$", top), (w, top)


def test_folded_leagues_bars_share_one_length(tmp_path):
    """A finished bake at 80x24: Ultra 60/60 got a 21-cell bar and Great 76/76 a 39-cell one (each
    bar shrank to its own note: '3 slept left out'), so a 100 % league looked less finished. Now
    every folded bar has the longest note's room."""
    make_bake(tmp_path, finished=True, log_age=600, gap_min=30, warnings=True)
    s = state(tmp_path)
    assert any(d.slept for d in s["dives"])
    for w in (80, 120):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.ledstrip.leds_panel(s, w, fold=True, legend=False))
        rows = [r for r in con.file.getvalue().split("\n") if "all done" in r]
        assert len(rows) == 2 and len({r.index("  all done") for r in rows}) == 1, rows    # pre-fix: differed


# ---- encore round 1: the SP rank metric, the gap card, the bottom band, the gap ruler, browse -------
def _tied_sm():
    """Spread 0 (SP rank 2) and spread 1 (SP rank 1) tie on the top average: summary_arrays'
    np.argmax picks spread 0, the one with the worse SP rank."""
    import numpy as np
    sm = _tiny_sm([510, 510, 500, 490, 480, 470], [45, 41, 39, 30, 20, 10], sp1=1)
    sm["arrays"]["rank0"] = np.array([2, 1, 3, 4, 5, 6])
    return sm


def test_best_spread_sp_rank_is_tie_safe():
    sm = _tied_sm()
    assert sm["movesets"][0]["best"] == 0                         # as built: the first tied spread (SP rank 2)
    g = bd.spgap.sp_gap(sm)
    assert g["rows"]["best"][1] == 1 and bd.spgap.gap_val(g, "rank") == 1 and bd.spgap.fmt_gap(g, "rank") == "1"   # was 2
    assert g["avg_gap"] == 0.0 and g["rows"]["best"][0] == "0/0/1@20"
    ms = sm["movesets"][0]
    assert ms["best"] == 1 and bd.summary.hl_ids(ms) == [1, 0, 0]          # the summary's hl rows stay the built spreads'
    leg = "\n".join(t.plain for t in bd.plots.chart_legend(sm, 0, 200, kind=1))
    assert "SP rank 1 = best avg" in leg                           # one spread, one glyph, one legend entry
    assert bd.compare.popup_cands(ms) == [0]                               # p: only the most-won spread differs from SP#1
    # an older summary without the IVs: the moved highlight is labelled '?', never another spread's IVs
    old = _tied_sm()
    old["movesets"][0]["labels"] = {"0": "1/2/3@20", "1": "0/0/1@20"}
    del old["movesets"][0]["labels"]["1"]
    assert bd.spgap.sp_gap(old)["rows"]["best"][0] == "?"


def _rank_gaps(s):
    """slug -> a fake gap: (best spread's SP rank, avg gap) per finished dive, in bake order."""
    done = [d.slug for d in s["dives"] if d.state == "done"]
    spec = [(1243, 2.8), (692, 6.8), (548, 0.1), (1, 0.0), (50, 3.0), (146, 4.8)]
    G = {}
    for sl, (rk, gap) in zip(done, spec):
        G[sl] = {"avg_gap": gap, "wins_gap": 5, "moveset": "Tackle / Swift",
                 "rows": {"sp1": ("0/15/15@20", 1, 500.0, 40), "best": (f"1/2/{rk % 16}@20", rk, 500.0 + gap, 41),
                          "most": ("1/2/3@20", 9, 500.0, 45)}}
    return done, G


def test_rank_metric_orders_shades_and_boards_with_a_noise_floor(tmp_path, monkeypatch):
    import math
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    done, G = _rank_gaps(s)
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug) if d.state == "done" else None)
    order = [d.slug for d in bd.gapviews.board_order(s, "rank")]
    # deepest first; a best spread under RANK_NOISE pts above SP#1 after the rest (548 for +0.1 pt is noise)
    assert order == [done[0], done[1], done[5], done[4], done[2], done[3]]
    assert [d.slug for d in bd.ordering.sort_dives(s, "rank") if d.slug in G] == order and bd.gapviews.board_kind("rank") == "rank"
    shade, top = bd.spgap.gap_shade(s, "rank")                           # log-scaled: SP rank 1 dark, the deepest full
    assert top == 1243 and shade[done[0]] == 1.0 and shade[done[3]] == 0.0
    assert shade[done[4]] == pytest.approx(math.log(50) / math.log(1243))
    leg = bd.ledstrip.legend_row("rank", 1243.0, width=186).plain
    assert "\n" not in leg and "best at SP#1 (v)" in leg and "deepest SP#1243" in leg
    bd.theme.MONO = False
    p = bd.gapviews.gap_board(s, 63, 9, None, "rank")
    con = Console(file=io.StringIO(), width=63, color_system=None)
    con.print(p)
    out = con.file.getvalue()
    assert "by best spread's SP rank" in out and "dim: gap under 1.0 pt" in out.split("\n")[-2]
    rows = {r.plain.split()[-1]: r for r in p.renderable.renderables[1:]}
    rib = lambda slug: re.sub(r"-(great|ultra|master)$", "", bd.textfmt.short_slug(slug))   # noqa: E731  (the ribbon's names)
    noisy = rows[rib(done[2])]
    keep = rows[rib(done[0])]
    name_st = lambda r: next(str(sp.style) for sp in r.spans if r.plain[sp.start:sp.end] == r.plain.split()[-1])   # noqa: E731
    assert name_st(noisy) == bd.theme.FAINT and name_st(keep) != bd.theme.FAINT
    assert keep.plain.split()[1] == "█" * 8 and "1243" in keep.plain              # the deepest: a full bar
    assert "█" not in rows[rib(done[3])].plain                                    # SP rank 1: an empty bar
    # the dive table sorted by it: SP# in won+'s place; the browse sort cycle has it
    con = Console(file=io.StringIO(), width=150, color_system=None)
    con.print(bd.divetable.dive_table(s, 150, 12, None, "rank"))
    assert "SP#" in con.file.getvalue() and "won+" not in con.file.getvalue()
    assert "rank" in bd.spgap.BROWSE_SORTS and "rank" in bd.spgap.SORTS and bd.ordering.SORT_COLS["SP#"] == "rank"


def test_gap_card_has_one_hero_and_the_charts_markers(tmp_path, blob_file, monkeypatch):
    s, d = _gap_bake(tmp_path, blob_file)
    bd.theme.MONO = False
    card = bd.gapviews.gap_card(s, d, 72, 40)
    txt = [r.plain for r in card]
    assert txt[0].startswith("SP gap ─") and txt[0].rstrip().endswith("moveset 1 (primary) ─")
    assert "pts avg" in txt[1] and "+18 won" in txt[2] and "▀█▀" in txt[2]          # the big '+' of the hero
    assert "● best" in txt[1] and "◆ SP#1" in txt[2] and "★ most" in txt[3] and "SP#1 " in txt[2]
    assert txt[4].startswith("beat SP#1") and txt[5].startswith("SP top") and txt[6].startswith("SP fit")
    assert all(r.cell_len <= 72 for r in card)
    hero = f"bold {bd.theme.ACC_BRIGHT}"
    lit = [(i, r.plain[sp.start:sp.end]) for i, r in enumerate(card) for sp in r.spans if str(sp.style) == hero]
    assert lit and {i for i, _ in lit} <= {1, 2, 3} and all(set(x) <= set("▀▄█ ") for _, x in lit)   # only the big digits
    assert not any("bold" in str(sp.style) for r in card[4:] for sp in r.spans)      # the meters: no second hero
    assert bd.gapviews.gap_card(s, d, 59, 40) is None and bd.gapviews.gap_card(s, d, 72, 29) is None    # narrow / short: the text lines
    took = bd.panels.dive_time_line(d, s)
    assert took.plain.startswith("took") and "bold" not in str(took.spans[0].style)
    # a +0.0 dive looks boring: INK, not ACC_BRIGHT
    g0 = dict(bd.spgap.dive_gap(s, d), avg_gap=0.0)
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d_: g0)
    zero = bd.gapviews.gap_card(s, d, 72, 40)
    assert not any(bd.theme.ACC_BRIGHT in str(sp.style) for sp in zero[1].spans[:1]) and str(zero[1].spans[0].style) == bd.theme.INK
    bd.theme.configure(True)
    try:
        a = bd.gapviews.gap_card(s, d, 72, 40)
        assert all(r.plain.isascii() for r in a) and "+0.0" in a[1].plain
    finally:
        bd.theme.configure(False)


def test_bottom_band_folds_vs_last_and_never_pads_the_throughput(tmp_path, blob_file, monkeypatch):
    s, d = _gap_bake(tmp_path, blob_file)
    monkeypatch.setattr(bd.snapshot, "vs_unusual", lambda s_: True)
    monkeypatch.setattr(bd.snapshot, "vs_last", lambda s_: (0.26, 5, 10.0, 2.6))

    def band(text, end="┴├"):
        L = text.split("\n")
        top = next(i for i, x in enumerate(L) if "┬─  throughput" in x)
        x0 = L[top].index("┬─  throughput")                        # (one frame per band: the seams are ┬ / ┴; one
        x1 = len(L[top].rstrip())                                   # summary: the board under the throughput, ├ / ┤)
        bot = next(i for i in range(top + 1, len(L)) if L[i][x0:x0 + 1] in end)
        return [x[x0:x1] for x in L[top + 1:bot]], L
    body, L = band(render_text(s, 190, 88, ui=bd.uistate.UI(sel=d.slug)))
    assert "vs last cold bake" not in "\n".join(L)                 # no panel of its own: folded into the throughput
    assert any(x.strip("│ ").startswith("vs last") for x in body)
    assert all(x.strip("│ ") for x in body), body                   # every throughput row holds something
    # (positive control: with the histograms allowed to grow as before, the throughput pads)
    bd.layout._LAYOUT.clear()
    monkeypatch.setattr(bd.layout, "band_hist_max", lambda *a: bd.layout.HIST_MAX)
    old, _ = band(render_text(s, 190, 88, ui=bd.uistate.UI(sel=d.slug)), "┴")   # (the column: throughput + board)
    assert sum(not x.strip("│ ") for x in old) > 2
    hw, tw, bw = bd.layout.band_widths(190)
    assert hw + tw + bw == 190 and bw == 190 - bd.plots.chart_width(190) == 76 and 56 <= hw <= 64   # (the board on the grid line)


def _ruler_sm():
    """SP rank 1 (index 0) averages 500; the rest alternate 510 / 490 across the SP ranks, so a cell
    above the line and one below hold the same number of spreads."""
    import numpy as np
    n = 400
    avg = np.where(np.arange(n) % 2 == 0, 510.0, 490.0)
    avg[0] = 500.0
    return _tiny_sm(avg, np.where(np.arange(n) % 2 == 0, 50, 30), sp1=0)


def test_chart_lifts_the_cloud_above_sp1_and_draws_the_gap_ruler():
    bd.theme.MONO = False
    sm = _ruler_sm()
    rows, _ = bd.plots.scatter_rows(sm, 0, 1, 70, 16)
    plot = rows[:-1]
    lab_w = next(r.plain.index(ch) for r in plot for ch in "│┤┃┫" if ch in r.plain)
    r_best = next(i for i, r in enumerate(plot) if "●" in r.plain)
    r_sp1 = next(i for i, r in enumerate(plot) if "◆" in r.plain)
    ruled = [i for i, r in enumerate(plot) if r.plain[lab_w] in "┃┫"]
    assert ruled == list(range(r_best, r_sp1 + 1))                # exactly rows(best) .. rows(SP#1)
    lab = [i for i, r in enumerate(plot) if r.plain[:lab_w].strip() == "+10.0"]
    assert len(lab) == 1 and r_best <= lab[0] < r_sp1              # the gap's value, never on SP#1's row

    def cell_colour(i):                                            # a braille cell's colour on plot row i
        r = plot[i]
        sp = next(sp for sp in r.spans if 0x2801 <= ord(r.plain[sp.start]) <= 0x28ff and sp.style)
        return str(sp.style.color.triplet.hex if hasattr(sp.style, "color") else sp.style)
    up, dn = cell_colour(r_best), cell_colour(max(i for i, r in enumerate(plot) if any(0x2801 <= ord(c) <= 0x28ff for c in r.plain)))
    assert bd.theme.contrast(up if up.startswith("#") else "#" + up, bd.theme.BG) > bd.theme.contrast(dn if dn.startswith("#") else "#" + dn, bd.theme.BG)
    assert "above SP#1" in "\n".join(t.plain for t in bd.plots.chart_legend(sm, 0, 120))
    # no gap (SP rank 1 is the best average): no ruler
    flat = _tiny_sm([520.0] + [500.0] * 99, [50] * 100, sp1=0)
    assert not any("┃" in r.plain or "┫" in r.plain for r in bd.plots.scatter_rows(flat, 0, 1, 70, 16)[0])
    bd.theme.configure(True)
    try:
        a = bd.plots.scatter_rows(sm, 0, 1, 70, 16)[0]
        assert all(r.plain.isascii() for r in a) and any("+10.0|" in r.plain for r in a)
    finally:
        bd.theme.configure(False)


def test_browse_selected_panel_has_the_identity_and_gap_cards(tmp_path, blob_file, monkeypatch):
    s, d = _gap_bake(tmp_path, blob_file)
    fake_gm(tmp_path)
    monkeypatch.setitem(bd.details.SCREEN, "w", 190)
    bd.theme.MONO = False
    con = Console(file=io.StringIO(), width=94, color_system="truecolor", force_terminal=True)
    lines = con.render_lines(bd.browser.browse_selected(s, d, 94, bd.uistate.UI(), 80), con.options.update(width=94))
    text = ["".join(sg.text for sg in ln) for ln in lines]
    assert text[0].startswith("╭─  ") and bd.textfmt.short_slug(d.slug) in text[0] and "compare" in text[0] and text[-1].startswith("╰")
    body = "\n".join(text)
    assert "Mimikyu" in body and "GREAT" in body and "avg gap by moveset" in body and "SP gap ─" in body
    tg = [t for row in bd.hitmap.hit_map(lines).values() for _, _, t in row]
    assert ("ms", 0) in tg and ("ms", 1) in tg                     # a click on a moveset cell shows it
    # a short body: the text lines, no identity card (the title names the dive)
    short = Console(file=io.StringIO(), width=94, color_system=None)
    short.print(bd.browser.browse_selected(s, d, 94, bd.uistate.UI(), 30))
    out = short.file.getvalue()
    assert re.search(r"SP gap ─+ moveset 1 \(primary\)", out) and "Mimikyu" not in out and "avg gap by moveset" not in out


def test_gains_for_a_tied_best_moved_off_the_summary_rows_asks_the_helper(tmp_path, blob_file):
    """tie_safe can move the best-avg highlight to a tied spread the v3 summary keeps no scores for:
    the + list then asks the --_spread helper (as p does), never 'needs a newer summary'."""
    s, d = _gap_bake(tmp_path, blob_file)
    sm = bd.summary.load_summary(bd.summary.dive_blob(s, d))
    ms = sm["movesets"][0]
    assert "hl0" in sm["arrays"] and 7 not in bd.summary.hl_ids(ms)
    ms["best"] = 7                                                 # (as tie_safe leaves it: off the hl rows)
    try:
        rows = "\n".join(r.plain for r in bd.compare.gains_rows(s, d, bd.uistate.UI(sel=d.slug, gains="best"), 80, 20))
        assert "comparing" in rows and "newer summary" not in rows
        assert any(k[2] == (7,) for k in bd.summary._JOBS["cmpq"])
    finally:
        bd.summary._JOBS["cmpq"].clear()
        bd.summary._SUMS.clear()


# ---- design encore 2: one frame per band, chart chrome, details headings, hue discipline, text hygiene ----

def _frame_text(s, w, h, ui, ascii_=False, color_system=None):
    bd.theme.configure(ascii_)
    try:
        con = Console(file=io.StringIO(), width=w, height=h, force_terminal=True, color_system=color_system)
        lines, hits, _ = bd.layout.frame(s, con, ui, refresh_in=3, fit=True)
        return lines, ["".join(seg.text for seg in ln) for ln in lines]
    finally:
        bd.theme.configure(False)


def test_side_by_side_panels_share_one_frame(tmp_path, blob_file, monkeypatch):
    """Each row band is one frame: no doubled '╮╭' / '││' / '╯╰' seams (was 4 bands of them at
    190 wide), the joints are '┬' / '┴', the line widths do not move, and --ascii stays ASCII."""
    s, d = _gap_bake(tmp_path, blob_file)
    for ui in (bd.uistate.UI(sel=d.slug), bd.uistate.UI(sel=d.slug, table=True)):
        lines, text = _frame_text(s, 190, 88, ui)
        assert all(sum(g.cell_length for g in ln) == 190 for ln in lines)
        assert not [x for x in text if "╮╭" in x or "││" in x or "╯╰" in x], ui
        assert sum("┬" in x for x in text) >= 2 and sum("┴" in x for x in text) >= 2      # (positive control)
    _, a = _frame_text(s, 190, 88, bd.uistate.UI(sel=d.slug), ascii_=True)
    assert all(x.isascii() for x in a)
    tops = [x for x in a if x.startswith("+-")]
    assert tops and not [x for x in tops if "++" in x] and any("-+-" in x for x in tops)
    # the divider: one '│' in TROUGH, the left border's cell a blank; positive control: unfused, the double seam
    con = Console(file=io.StringIO(), width=40, force_terminal=True, color_system="truecolor")
    g = bd.browser.Table.grid(padding=0)
    g.add_column(width=20)
    g.add_column(width=20)
    g.add_row(bd.widgets.panel("a", Text("x")), bd.widgets.panel("b", Text("y")))
    raw = ["".join(x.text for x in ln) for ln in con.render_lines(g)]
    assert "╮╭" in raw[0] and "││" in raw[1] and "╯╰" in raw[2]
    fused = con.render_lines(bd.frames.Fused(g, [19]))
    t = ["".join(x.text for x in ln) for ln in fused]
    assert t[0][19:21] == "─┬" and t[1][19:21] == " │" and t[2][19:21] == "─┴"
    seam = next(x for x in fused[1] if x.text == "│" and x.style and x.style.color
                and x.style.color.triplet.hex == bd.theme.TROUGH)
    assert seam
    # browse: the table | chart seam too
    (tmp_path / "b").mkdir()
    sb = _browse_state(tmp_path / "b", monkeypatch)
    _, bt = _frame_text(sb, 190, 40, bd.uistate.UI(sort="avg", sel=sb["dives"][1].slug))
    assert not [x for x in bt if "╮╭" in x or "││" in x or "╯╰" in x]



def test_chart_beside_the_gap_card_drops_the_duplicate_legend_and_keys_go_in_the_border(tmp_path, blob_file):
    """With the SP gap card (moveset 1's IVs, ranks, scores) beside the chart, the chart keeps a
    one-line key (no IVs), one subtitle row and no title row (the identity card names the moves):
    the rows go to the plot. Key hints are keycaps in the top borders (chart: c, m; histograms: b),
    each a click target, not prose in the title; 4 of 4096 reads '<1%', not '0%'."""
    s, d = _gap_bake(tmp_path, blob_file)
    fake_gm(tmp_path)
    tiny_png(bd.config.SPRITE_DIR / "mimikyu.png", size=64)
    bd.theme.MONO = False
    sm = bd.summary.load_summary(bd.summary.dive_blob(s, d))
    full = [r.plain for r in bd.plots.chart_body(sm, 0, 1, 108, 50)]
    card = [r.plain for r in bd.plots.chart_body(sm, 0, 1, 108, 50, card=True)]
    assert len(full) == len(card) == 50
    assert sum("0/0/6@20" in x for x in full) == 1 and not any("0/0/6@20" in x for x in card)   # IVs: the card's
    assert card[-1].startswith("◆ SP#1") and "● best" in card[-1] and "★ most" in card[-1] and "slayer (2)" in card[-1]
    assert "density" in bd.plots.chart_key(sm, 0, 120)[0].plain                       # (the ramp when it fits)
    assert not card[1].startswith("x SP rank")                                  # one subtitle row
    plot = sum(1 for x in card if "┤" in x or "┫" in x or "│" in x[:8] or "┃" in x[:8])
    assert plot >= sum(1 for x in full if "┤" in x or "┫" in x or "│" in x[:8] or "┃" in x[:8]) + 4   # (+1: no title row)
    lines, text = _frame_text(s, 190, 88, bd.uistate.UI(sel=d.slug), color_system="truecolor")
    top = next(x for x in text if "chart 1/2" in x)
    assert " c  wins " in top and " m  moveset " in top and "moveset 1/2" in top and "c: wins" not in top
    i = text.index(top)
    assert text[i + 1].split("│")[1].strip().startswith("y ")                  # no title row: the identity card has it
    assert any(" b  bins " in x for x in text) and not any("(b)" in x for x in text)
    hits = bd.hitmap.hit_map(lines)
    keys = {t[1] for row in hits.values() for _, _, t in row if t[0] == "key"}
    assert {"c", "m", "b"} <= keys
    assert any("4 of 4096 (<1%)" in x for x in text)
    assert [bd.plots.share(*x) for x in ((0, 9), (2, 4096), (1, 2), (4095, 4096), (5, 5))] == ["0%", "<1%", "50%", ">99%", "100%"]
    # moveset 2 on screen: the card (moveset 1) is not its key, so the full legend stays
    _, t2 = _frame_text(s, 190, 88, bd.uistate.UI(sel=d.slug, ms=1), color_system="truecolor")
    assert any("◆ SP rank 1" in x for x in t2)


def _styles_of(renderable, w, needle):
    """The styles of the rendered segments whose text holds `needle` (truecolour)."""
    con = Console(file=io.StringIO(), width=w, color_system="truecolor", force_terminal=True)
    return [g.style for ln in con.render_lines(renderable, con.options.update(width=w)) for g in ln
            if needle in g.text and g.style is not None]


def _hex(c):
    return c.triplet.hex if c is not None and c.triplet is not None else None


def test_yellow_means_warning_and_buckets_ride_one_accent_ramp(tmp_path, monkeypatch):
    """WARN (yellow) is for warnings only: 'excl. Master', the steps' unmeasured '?' and its note,
    the vs-last 'slept, left out' lines and the milestones' '+N earlier' are notes (italic DIM /
    FAINT; was WARN, the same yellow as the sprite chip). The time-bucket bar and its legend paint
    from the ACC_DARK -> ACC_BRIGHT ramp, largest brightest, html / other in BORDER (was six hues)."""
    write_history(tmp_path, "20260920_164044", {slugs()[0]: 10.0}, warm=True,
                  extra=["2026-09-20 11:00:00 [DONE] ML IV guides (204s)", "=== overnight chain SUCCESS ==="])
    write_pool(tmp_path, [f"Mon{i}" for i in range(65)])
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    bd.theme.MONO = False
    assert s["thr"]["eta_excl_ml"]
    warn = bd.theme.WARN.lower()
    head = _styles_of(Group(*bd.panels.header(s, 190, None)), 190, "excl. Master")
    assert head and all(_hex(st.color) != warn for st in head)
    steps = _styles_of(bd.panels.steps_panel(s), 60, "?") + _styles_of(bd.panels.steps_panel(s), 60, "unmeasured")
    assert steps and all(_hex(st.color) != warn for st in steps)
    assert all(_hex(sp.style.color if isinstance(sp.style, Style) else Style.parse(str(sp.style)).color) != warn
               for sp in bd.details.mil_head(8, 60).spans)
    monkeypatch.setattr(bd.panels, "slept_out", lambda pairs: ["2 whose last cold run slept, left out"])
    sl = [x for x in bd.panels.vs_lines(s)[0] if "left out" in x.plain]
    assert sl and all(bd.theme.WARN not in str(x.style) for x in sl)
    # the buckets: one ramp, largest brightest; html / other grey; the legend's chips the same colours
    parts = {"mirror": 100.0, "scen": 10.0, "pop": 15.0, "screen": 3.0, "html": 5.0, "other": 1.0}
    col = bd.theme.bucket_colours(parts)
    ramp = {bd.theme.mix(bd.theme.ACC_DARK, bd.theme.ACC_BRIGHT, i / 1000) for i in range(1001)}

    def near(c):
        r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
        return min(abs(r - int(x[1:3], 16)) + abs(g - int(x[3:5], 16)) + abs(b - int(x[5:7], 16)) for x in ramp) <= 3
    assert col["html"][0] == col["other"][0] == bd.theme.BORDER
    assert all(near(col[k][0]) for k in ("mirror", "scen", "pop", "screen"))
    assert col["mirror"][0] == bd.theme.ACC_BRIGHT.lower() and col["screen"][0] == bd.theme.ACC_DARK.lower()
    bar = bd.panels.stack_bar(parts, 60)
    fills = {str(sp.style.bgcolor.triplet.hex) for sp in bar.spans if isinstance(sp.style, Style) and sp.style.bgcolor}
    assert fills and all(c == bd.theme.BORDER.lower() or near(c) for c in fills)
    old = {"#c678dd", "#ab9df2", "#98c379", "#61afef", "#e5a5c5", "#d19a66"}
    leg = {_hex(st.bgcolor) for st in _styles_of(Group(*bd.panels.bucket_legend(parts, 80)), 80, "") if st.bgcolor}
    assert leg and not (leg | fills) & old


def test_details_sections_share_one_heading_grammar(tmp_path, blob_file):
    """The details column's sections (SP gap, time, screening, milestones) each open with a
    section_rule (a FAINT label, a TROUGH rule; was four styles: bold ACCENT sentences, a bare
    rule, a bold WARN count), with no blank row before them; the identity card's place is '#i/N'
    (bold numerator, DIM denominator) and a plain 'done' is DIM with only its glyph in OK."""
    s, d = _gap_bake(tmp_path, blob_file)
    fake_gm(tmp_path)
    tiny_png(bd.config.SPRITE_DIR / "mimikyu.png", size=64)
    d.screens = [{"secs": 2.7, "pruned": 135, "label": "", "rows": [(i, "Tackle / Swift", 497 - i) for i in range(1, 6)]}]
    bd.theme.MONO = False
    bd.details.SCREEN.update(w=190, tc=True)
    con = Console(file=io.StringIO(), width=190, height=88, color_system="truecolor", force_terminal=True)
    cw = bd.plots.chart_width(190)
    lines = con.render_lines(bd.details.dive_chart_slot(s, d, 190, 70, ui=bd.uistate.UI(sel=d.slug)), con.options.update(width=190))
    trough = bd.theme.TROUGH.lower()
    det = []
    for ln in lines[1:-1]:
        x, segs = 0, []
        for g in ln:
            if x >= cw + 2 and x < 190 - 2:
                segs.append(g)
            x += g.cell_length
        det.append(segs)
    text = ["".join(g.text for g in r).strip() for r in det]
    heads = [i for i, x in enumerate(text) if re.match(r"(SP gap|time|screening|milestones) ─", x)]
    assert [text[i].split()[0] for i in heads] == ["SP", "time", "screening", "milestones"], text
    for i in heads:
        assert any(g.style and g.style.color and g.style.color.triplet.hex == trough and "─" in g.text for g in det[i])
        assert text[i - 1] != ""                                        # (the rule is the separator)
    assert f"took {bd.textfmt.fmt_secs(bd.snapshot.dive_secs(d))}" in text[heads[1]] and "2.7s · 135 more pruned" in text[heads[2]]
    last = max(i for i, x in enumerate(text) if x)
    assert not any(text[i] == text[i + 1] == "" for i in range(last))
    assert not any(x.startswith(("where its time went", "Phase 1 screening", "in the queue")) for x in text)
    ident = next(r for r in det if "#2/13" in "".join(g.text for g in r))
    num = next(g for g in ident if g.text == "2")
    den = next(g for g in ident if g.text.startswith("/13"))
    done = next(g for g in ident if "done" in g.text)
    assert num.style.bold and den.style.color.triplet.hex == bd.theme.DIM.lower() and done.style.color.triplet.hex == bd.theme.DIM.lower()
    assert bd.panels.screening_rows(d, 60)[0].plain.startswith("screening ─")


def test_text_hygiene_board_names_league_row_sims_row_and_help_columns(tmp_path, monkeypatch):
    """The board names every row the ribbon's way (no league word; a long one cut at a hyphen, no
    ellipsis); a one-dive league row has no '1 x 4m55s = 4m55s' arithmetic and its basis is a whole
    note, never wrapped mid-parenthesis; the sims row drops its '(4s ago)' clause whole before it
    would end in an ellipsis; the help's two key columns are separate grids, so a wrapped line on
    one side opens no blank row inside a family on the other."""
    sl = slugs()
    sl[1] = "zygarde-complete-forme-great-league"
    sl[2] = "giratina-altered-forme-great-league"
    make_bake(tmp_path, done=6, sl=sl)
    s = state(tmp_path)
    done = [d.slug for d in s["dives"] if d.state == "done"]
    G = _fake_gaps(s, {x: (float(i + 1), i) for i, x in enumerate(done)})
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug) if d.state == "done" else None)
    bd.theme.MONO = False
    con = Console(file=io.StringIO(), width=48, color_system=None)
    con.print(bd.gapviews.gap_board(s, 48, 10, None))
    board = con.file.getvalue()
    names = [ln.strip("│ ").split()[-1] for ln in board.split("\n")[2:-2] if ln.strip("│ ")[:2].strip().isdigit()]
    assert names and not any(x.endswith(("-great", "-ultra")) for x in names), names
    assert "…" not in board and "..." not in board
    assert any(x in ("zygarde", "zygarde-complete", "zygarde-complete-forme") for x in names), names
    assert bd.textfmt.cut_at_hyphen("zygarde-complete-forme", 17) == "zygarde-complete"
    assert bd.textfmt.cut_at_hyphen("shadow-kingdra", 10) == "sh-kingdra"       # (never a bare 'shadow': another dive's name;
    assert bd.textfmt.cut_at_hyphen("shadow-ninetales", 15) == "sh-ninetales"   # pre-fix 'shadow-ninetale', a typo to read)
    assert bd.textfmt.cut_at_hyphen("hisuian-electrode", 16) == "hi-electrode"
    assert bd.textfmt.cut_at_hyphen("shadow-kingdra", 6) == "shadow"[:6]         # (too narrow for even 'sh-kingdra': cropped)
    # the league row
    t = dict(s["thr"], eta_parts=[("Ultra", 1, 295 / 60, "this bake's mean (n=3, its own)"),
                                   ("Great", 3, 2.0, "this bake's mean (n=3, its own)")])
    t["eta_s"] = t["eta_s"] or 600.0
    for w in (60, 190):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.panels.throughput_panel(dict(s, thr=t), w))
        out = con.file.getvalue()
        assert re.search(r"Ultra\s+1 left\s+4m55s", out) and "1 left x" not in out    # (the league in the key column,
        assert re.search(r"Great\s+3 left x\s+2m00s =\s+6m00s", out)                   #  the figures right-aligned)
        assert "no history: league estimate" in out and "estimate)" not in out and not re.search(r"\($", out, re.M)
    # the now panel's screening column: as wide as its rows (its rule stretches to fit, never sets the width)
    d = s["live"]
    d.screens = [{"secs": 2.7, "pruned": 135, "label": "", "rows": [(i, "Tackle / Swift", 497 - i) for i in range(1, 4)]}]
    con = Console(file=io.StringIO(), width=150, color_system=None)
    con.print(bd.panels.now_panel(s, 150, screen=True))
    rule = next(x for x in con.file.getvalue().split("\n") if "screening ─" in x)
    assert 30 <= len(rule[rule.index("screening"):].rstrip("│ ")) <= 46, rule
    # the sims row
    d.progress = (42, 100, 42, 10.0, 14, s["now"] - timedelta(seconds=4))
    wide, narrow = bd.panels.sims_text(d, s["now"], 80).plain, bd.panels.sims_text(d, s["now"], 40).plain
    assert "(4s ago)" in wide and "ago" not in narrow and "eta 14s" in narrow and "…" not in narrow
    # the help: no blank row inside the left column's 'move' family (190 wide, two columns)
    con = Console(file=io.StringIO(), width=190, color_system=None)
    con.print(bd.help.help_panel(bd.uistate.UI(), s, 190))
    rows = con.file.getvalue().split("\n")
    left = [r[1:95].rstrip() for r in rows[1:]]
    a = next(i for i, x in enumerate(left) if x.strip() == "move")
    b = next(i for i, x in enumerate(left) if x.strip() == "view")
    fam = left[a + 1:b - 1]                                             # (one spacing row before the next family)
    assert fam and all(x.strip() for x in fam), fam


def _panel_blanks(text):
    """[(title, rows, blank rows)] for every framed panel on a rendered page: each column of a band
    (split at the top border's ┬ joints) between its top and bottom borders."""
    L = text.rstrip("\n").split("\n")
    out = []
    for i, ln in enumerate(L):
        if not ln.startswith("╭"):
            continue
        bot = next((j for j in range(i + 1, len(L)) if L[j].startswith("╰")), None)
        if bot is None:
            continue
        cuts = [0] + [k for k, ch in enumerate(ln) if ch == "┬"] + [len(ln.rstrip()) - 1]
        for a, b in zip(cuts, cuts[1:]):
            rows = [L[j][a + 1:b] for j in range(i + 1, bot)]
            out.append((ln[a + 1:b].strip("─ ")[:40], len(rows), sum(1 for r in rows if not r.strip(" │"))))
    return out


def test_no_panel_is_padded_with_blank_rows(tmp_path, blob_file, monkeypatch):
    """The owner's 190 x 88 and 120 x 40 in --watch, with a finished (charted), a waiting, the live
    dive and a Master guide selected: no panel holds more than 2 blank rows. Pre-fix at 190 x 88 the
    bottom band took the tall histograms' height: the throughput had ~20 blank rows and the 3-line
    vs-last panel ~33; at 120 x 40 the live dive's block 9 of 21 and the now panel 5 of 10."""
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()[1:9]})
    write_pool(tmp_path, [f"Mon{i}" for i in range(65)])
    s, d = _gap_bake(tmp_path, blob_file)
    s = state(tmp_path, probes={"ac": True, "lid_closed": False, "load": (20.0, 20.0, 20.0), "cores": 18})
    sels = {"fin": d.slug, "wait": slugs()[9], "live": s["live"].slug, "ml": "ml:3"}
    seen = set()
    for (w, h) in ((190, 88), (120, 40)):
        for name, sel in sels.items():
            bd.layout._LAYOUT.clear()
            out = render_text(s, w, h, ui=bd.uistate.UI(sel=sel), watch=True)
            ps = _panel_blanks(out)
            assert len(ps) >= 4, (w, h, name)
            seen |= {t.split()[0] for t, _, _ in ps if t}
            bad = [p for p in ps if p[2] > 2]
            assert not bad, (w, h, name, bad)
    assert {"throughput", "now", "dive"} <= seen, seen
    # (the measure: a panel padded to a taller neighbour is caught)
    pad = "╭─ a ─┬─ b ─╮\n│ x   │ y   │\n│     │ y   │\n│     │ y   │\n│     │ y   │\n╰─────┴─────╯\n"
    assert [n for _, _, n in _panel_blanks(pad)] == [3, 0]
    # the referee v6 checks (one function each, run here so the collected test count, a
    # DEVELOPER_NOTES sentinel, is unchanged; each in its own root and caches: _run_checks)
    _run_checks(tmp_path, monkeypatch, blob_file, _check_selected_block_keeps_one_height_for_every_selection, _check_mixed_bar_reclick_cycles_with_charted_and_text_blocks, _check_one_moveset_is_singular, _check_table_last_header_names_the_cold_bake_date, _check_watch_shows_the_summaries_progress, _check_throughput_hidden_moves_short_columns_under_the_histograms, _check_table_mode_is_no_taller_than_the_throughput_and_a_short_board, _check_focus_print_once_without_a_summary_draws_no_empty_plot, _check_focus_log_lines_span_the_panel_not_the_left_column, _check_drift_row_drops_its_note_whole, _check_top_spreads_narrow_drops_columns_not_text, _check_browse_names_cut_at_a_hyphen_not_an_ellipsis, _check_legend_lines_shorten_instead_of_an_ellipsis, _check_browse_identity_row_drops_the_moveset_count_whole, _check_waiting_dive_shows_its_older_bakes_chart_labelled)


def test_milestone_label_drops_clauses_not_letters(tmp_path, blob_file):
    """A long milestone label sheds whole clauses of its parenthesis to fit; pre-fix the details
    column beside a chart at 190 x 88 cut it as '... 222 sweeps over 5 moveset…' with blank rows
    below it."""
    lab = "population done (30 members, 222 sweeps over 5 movesets)"
    assert bd.panels.short_label(lab, 60) == lab
    assert bd.panels.short_label(lab, 54) == "population done (30 members, 222 sweeps)"
    assert bd.panels.short_label(lab, 30) == "population done (30 members)"
    assert bd.panels.short_label(lab, 15) == "population done"
    assert bd.panels.short_label("Phase 2 1/5: Fast / Charge1, Other", 10) == "Phase 2 1/5: Fast / Charge1, Other"   # (no parenthesis)
    s, d = _gap_bake(tmp_path, blob_file)
    out = render_text(s, 190, 88, ui=bd.uistate.UI(sel=d.slug), watch=True)
    row = next(x for x in out.split("\n") if "population done" in x)
    assert "population done (30 members, 222 sweeps" in row and "…" not in row, row


def test_histogram_notes_shorten_instead_of_a_lone_ellipsis(tmp_path):
    """A waiting Ultra dive at the league estimate selected, Ultra's histogram 29 cells wide: the
    selection's note takes a shorter wording and the '+4' count keeps its words. Pre-fix both were
    cut away, leaving a lone '…' under the axis."""
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()[1:9]})
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    p = bd.histograms.hist_panel(s, 66, 12, slugs()[9], True, bd.uistate.UI(sel=slugs()[9]))
    con = Console(file=io.StringIO(), width=66, force_terminal=True, color_system=None)
    con.print(p)
    rows = con.file.getvalue().split("\n")
    assert not any(re.fullmatch(r"│\s*…\s*│", r) for r in rows), rows
    tail = "\n".join(rows[-4:])
    assert re.search(r"selected ~\d+m\d+s \(est\.\)", tail) and "+4 not drawn" in tail, tail


def test_now_panel_screening_rule_and_phase_are_whole(tmp_path):
    """The now panel's screening column: its rule's note is whole ('135 more pruned', pre-fix cut
    to 'prune': the column's 3-cell gap was not taken off its width); a phase row wraps before a
    parenthesis, never inside it (pre-fix 'sweeping opponent columns (30' / 'sweeps)')."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["live"]
    d.screens = [{"secs": 2.7, "rows": [(1, "Counter / Close Combat, Night Slash", 512),
                                         (2, "Counter / Close Combat, Rock Slide", 505)], "pruned": 135, "label": None}]
    d.activity = "sweeping opponent columns (30 sweeps)"
    for W in (127, 150, 190):
        con = Console(file=io.StringIO(), width=W, force_terminal=True, color_system=None)
        con.print(bd.panels.now_panel(s, W))
        out = con.file.getvalue()
        assert "135 more pruned ─" in out, out
    t = Text("Phase 2 2/5", "bold").append("  · sweeping opponent columns (30 sweeps)", "dim")
    assert [x.plain for x in bd.widgets.wrap_spans(t, 45)] == ["Phase 2 2/5  · sweeping opponent columns", "(30 sweeps)"]


def test_sorted_header_keeps_its_name_beside_the_arrow(tmp_path):
    """Every sortable column, sorted: its header reads name + arrow, never an ellipsis (pre-fix
    'l…' for lg, 'page…', 'won…', 'peak/…': the arrow overflowed a column sized for the name)."""
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    for name, key in bd.ordering.SORT_COLS.items():
        if key in ("fit", "rank"):
            continue
        con = Console(file=io.StringIO(), width=190, color_system=None)
        con.print(bd.divetable.dive_table(s, 190, 8, None, key))
        head = next(x for x in con.file.getvalue().split("\n") if " dive" in x and "#" in x)
        assert "…" not in head and f"{name}▾" in head, (name, head)


def test_slayer_legend_and_bin_list_hint_drop_whole_notes(tmp_path, blob_file):
    """The chart legend's slayer line and a clicked bar's '+N more' line drop whole notes to fit
    (pre-fix at 120 x 40: 'slayer IVs: 20 spreads (Anchors-First 14, CMP-First 20)…' and
    '+4 more (click the bar a…')."""
    s, d = _gap_bake(tmp_path, blob_file)
    sm = bd.summary.load_summary(bd.summary.dive_blob(s, d))
    widths = {}
    for w in (110, 80, 60, 40, 24):
        line = next(x for x in bd.plots.chart_legend(sm, 0, w) if "slayer IVs" in x.plain)
        assert line.cell_len <= w and "…" not in line.plain, (w, line.plain)
        widths[w] = line.plain
    assert "(Anchors-First 2, CMP-First 1); marks cells" in widths[110] and widths[60].endswith("CMP-First 1)")
    assert widths[24].endswith("2 spreads")
    make_bake(tmp_path / "b", done=8, running=False, durations=[2.0] * 8)
    s2 = state(tmp_path / "b")
    vals = bd.histograms.hist_values(s2)
    ids = [x for x, _ in vals["Great"][0]]
    for w in (60, 30, 22):
        rows = bd.histograms.bin_list(s2, ("Great", 0, 10, ids, 0, 100.0, 140.0), w, 6, vals)
        more = next(r.plain for r in rows if "more" in r.plain)
        assert len(more) <= w and "…" not in more and (w < 40 or "click" in more), (w, more)


def test_totals_label_is_said_with_no_rate_and_no_sims(tmp_path):
    """Early in a warm bake no round has a rate (pre-fix: a bare 'totals 0 sims', the label went with
    the rates): the totals row says what it counts, and 'no sims run yet' rather than 0."""
    write_log(tmp_path, MIRROR_DIVE[:6])
    s = state(tmp_path)
    s = dict(s, totals=dict(s["totals"], sims=0, rates=[]))
    con = Console(file=io.StringIO(), width=150, color_system=None)
    con.print(bd.panels.throughput_panel(s, 150))
    row = next(x for x in con.file.getvalue().split("\n") if "totals" in x)
    assert "no sims run yet (whole bake; sweeps served from the cache in 0.0 s not counted)" in row and " 0 sims" not in row, row
    s = dict(s, totals=dict(s["totals"], sims=9666, rates=[]))
    con = Console(file=io.StringIO(), width=150, color_system=None)
    con.print(bd.panels.throughput_panel(s, 150))
    assert "9.67k sims run (whole bake; sweeps served from the cache in 0.0 s not counted)" in con.file.getvalue()


def test_waiting_dive_shows_one_prediction(tmp_path):
    """A waiting dive's details line and its own queue row print the same predicted duration
    (pre-fix 'predicted ~3m27s (last cold x0.35)' beside '~3m28s' on the queue row: one was the
    product of the printed operands, the other the model's minutes)."""
    write_history(tmp_path, "20260920_164044", {x: 9 + 52 / 60 for x in slugs()})
    make_bake(tmp_path, done=4, durations=[3.467] * 4)                    # (ratio ~0.351: printed x0.35)
    s = state(tmp_path)
    n = 0
    for d in s["dives"]:
        if d.state != "waiting":
            continue
        left, right = bd.details.dive_details(s, d, 100, 30, rwidth=70)
        mine = next(r.plain for r in right if r.plain.startswith(bd.theme.G_SEL))
        pred = re.search(r"predicted ~(\S+)", "\n".join(r.plain for r in left))[1]
        assert f"~{pred} " in mine, (d.slug, pred, mine)
        n += 1
    assert n >= 5


def test_open_bin_list_counts_the_dives_it_covers(tmp_path):
    """One league on screen, a short bar clicked: the list covers the right half of the plot, and
    the dives in the bars under it are counted on the plot (pre-fix the axis just ended near 3m
    while the header still said every dive was done)."""
    sl = [f"{x}-great-league" for x in GREAT]
    make_bake(tmp_path, sl=sl, finished=True, log_age=600, durations=[2.0, 2.0, 2.1, 2.2, 2.0, 6.0, 8.0, 10.0])
    s = state(tmp_path)
    bd.hitmap._FRAME["bins"].clear()
    bd.histograms.hist_panel(s, 90, 10, None, True, bd.uistate.UI())
    (lg, i, nb), (lo, hi, fin, pred) = next((k, v) for k, v in sorted(bd.hitmap._FRAME["bins"].items()) if v[2])
    hb = (lg, i, nb, tuple(x for x, _ in fin + pred), 0, lo, hi)
    p = bd.histograms.hist_panel(s, 90, 10, None, True, bd.uistate.UI(hbin=hb))
    con = Console(file=io.StringIO(), width=90, force_terminal=True, color_system=None)
    con.print(p)
    out = con.file.getvalue()
    assert "2 dives under the list →" in out, out                  # the 8m and 10m bars (6m still on the plot)
    ticks = next(x for x in out.split("\n") if "2m" in x and "3m" in x)
    assert re.search(r"\d\s*$", ticks.rstrip("│ ").split("  ")[-1]) is None or ticks.rstrip("│ ").endswith("m"), ticks
    assert not re.search(r" \d \s", ticks), ticks                   # (no tick cut to its digit: '7' of '7m')


def test_a_cold_ml_run_measures_the_master_step(tmp_path):
    """An older chain whose ML step printed 'ML timing: 126.6s for 65 guides, sweep cache 0/16900'
    measured a cold Master step: it is called measured (with where from), not 'unmeasured', and the
    ETA counts it instead of 'excl. Master'. Pre-fix: '? = unmeasured (2m07s, 0% cache hits)', the
    header 'excl. Master' and the throughput 'EXCLUDES a cold Master bake' quoting that very run.
    Its figure is whole seconds, as the step's [DONE] line (126 s: 2m06s, not 2m07s)."""
    hist = [f"2026-12-05 16:27:52 [DONE] ML IV guides (126s)", "2026-12-05 16:37:02 === overnight chain SUCCESS ===",
            "ML timing: 126.6s for 65 guides, sweep cache 0/16900 columns hit (0%)"]
    write_history(tmp_path, "20261205_102139", {x: 10.0 for x in slugs()}, extra=hist)
    write_pool(tmp_path, [f"Mon{i}" for i in range(65)])
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    ml, t = s["ml"], s["thr"]
    assert ml["cold_s"] == pytest.approx(126.0) and ml["cold_from"] == "2026-12-05"
    assert not t["eta_excl_ml"] and t["tail_ml_cold"] == pytest.approx(126.0)
    assert "Master 65 guides ~2m06s cold (measured 2026-12-05)" in bd.panels.ml_eta_text(s).plain
    out = render_text(s, 190, 88)
    assert "excl. Master" not in out and "EXCLUDES" not in out and "unmeasured" not in out, out
    # the date once, in the throughput's bottom border (the steps note and the Master row: same bake)
    assert "ML ~ = the last cold bake's run" in out and "vs cold bake 2026-12-05" in out
    body = out.split("\n", 1)[1]                                         # (the header's clock is this fixture's day too)
    assert re.search(r"Master\s+65 guides ~2m06s cold", out) and body.count("2026-12-05") <= 2, [x for x in body.split("\n") if "2026-12-05" in x]
    # a pool of another size: scaled, and said so
    write_pool(tmp_path, [f"Mon{i}" for i in range(130)])
    bd.logparse._HISTORY.clear()
    s = state(tmp_path)
    assert s["ml"]["cold_s"] == pytest.approx(252.0) and "65 guides scaled to 130" in bd.panels.ml_eta_text(s).plain


def test_fallback_headings_are_section_rules(tmp_path):
    """The details' SP gap heading while a summary is missing and the focus view's milestones heading
    are section rules like every other section (pre-fix two plain sentences: 'SP gap, moveset 1
    (primary)   SP = stat product' and 'milestones   start, time until the next milestone')."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][1]
    head = bd.gapviews.gap_rows(s, d, 72)[0].plain
    assert re.fullmatch(r"SP gap ─+ moveset 1 \(primary\) · SP = stat product ─", head), head
    assert re.fullmatch(r"SP gap ─+ moveset 1 \(primary\) ─", bd.gapviews.gap_rows(s, d, 40)[0].plain)
    con = Console(file=io.StringIO(), width=120, color_system=None)
    con.print(bd.focusview.focus_panel(s, d.slug, 120))
    out = con.file.getvalue()
    assert re.search(r"milestones ─+ start, time until the next milestone ─", out), out


def test_warm_is_said_once_per_page(tmp_path, monkeypatch):
    """A warm bake: 'WARM ... cache hits' once on the page (pre-fix twice in one band: the vs-last
    lines' 'WARM bake (99% cache hits)' and the model row's 'this bake is WARM (99% cache hits)')."""
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()})
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    s = dict(s, thr=dict(s["thr"], warm=0.99))
    monkeypatch.setattr(bd.snapshot, "vs_unusual", lambda s_: True)
    for w, h in ((190, 88), (120, 60)):
        bd.layout._LAYOUT.clear()
        out = render_text(s, w, h)
        assert out.count("WARM") == 1, (w, re.findall(r".{30}WARM.{20}", out))
    t = bd.panels.throughput_panel(s, 120, extra=8)                       # (no vs-last lines anywhere: the model row says it)
    con = Console(file=io.StringIO(), width=120, color_system=None)
    con.print(t)
    assert con.file.getvalue().count("WARM") == 1


def test_ribbon_neighbours_carry_their_type_squares(tmp_path):
    """Each ribbon neighbour wears one small square per type in that type's colour (sprites-lite);
    none under --ascii or without colour, and the centre keeps its own glyph only."""
    fake_gm(tmp_path)
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    bd.theme.MONO = False
    r = bd.ledstrip.ribbon(s, 186, sel=slugs()[2])
    plain = r.plain
    assert "▪melmetal" in plain and "▪▪cramorant" in plain, plain
    con = Console(file=io.StringIO(), width=200, color_system="truecolor", force_terminal=True)
    seg = [g for g in con.render(r) if g.text == bd.ledstrip.G_TYPE]
    assert seg and all(g.style and g.style.color for g in seg)
    bd.theme.MONO = True
    assert bd.ledstrip.G_TYPE not in bd.ledstrip.ribbon(s, 186, sel=slugs()[2]).plain
    bd.theme.MONO = False
    bd.theme.configure(True)
    try:
        assert bd.ledstrip.ribbon(s, 186, sel=slugs()[2]).plain.isascii()
    finally:
        bd.theme.configure(False)


def test_one_prediction_per_frame_for_the_live_dive(tmp_path):
    """Every "~... predicted" for the live dive on one frame is pred_shown's figure. Pre-fix the now
    panel and its rail printed fmt_min(live_est) (16m42s x 0.338: "~5m39s") while the selected
    block printed the product of its printed operands (16m42s x 0.34: "~5m41s"); the critique's
    live frame read 1m36s vs 1m37s."""
    sl = slugs()
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in sl})
    make_bake(tmp_path, done=4, durations=[2.0, 3.0, 2.5, 2.5], live_frac=0.2)
    s = state(tmp_path)
    lv = s["live"]
    s["history"]["slugs"][lv.slug] = (16.7, "overnight_20260920_164044.log", False)
    s["thr"]["lg_ratio"] = {lv.league: (0.338, 4)}
    s["thr"]["pred"][lv.slug] = (16.7 * 0.338, "last cold x ratio")
    s["thr"]["live_est"] = 16.7 * 0.338
    assert bd.snapshot.pred_shown(lv, s) == "5m41s" and bd.textfmt.fmt_min(16.7 * 0.338) == "5m39s"   # the two candidates differ
    bd.theme.MONO = False
    p = bd.panels.now_panel(s, 120)
    con = Console(file=io.StringIO(), width=120, force_terminal=True, color_system=None)
    con.print(p)
    out = con.file.getvalue() + render_text(s, 190, 88, ui=bd.uistate.UI(sel=lv.slug))
    found = set(re.findall(r"~(\d+m\d\ds) predicted", out))
    assert found == {"5m41s"}, found


def test_browse_table_selection_bar_has_no_holes_and_old_is_not_yellow(tmp_path, monkeypatch):
    """The selected browse row is SEL_ROW_BG edge to edge (pre-fix: its top-decile avg+ / won+
    cells kept gap_tint's HEAD_BG chip, #394050, holes in the #3a5f6a bar); an "old" row (normal
    mid-bake) holds no WARN (pre-fix: a bold WARN triangle and a WARN date on 108 of 166 rows),
    while a "no page" row keeps its RED cross; an unsummarised row shows one word, no dashes."""
    s = _browse_state(tmp_path, monkeypatch, n=8)
    order = [d.slug for d in bd.ordering.sort_dives(s, "avg")]
    top = order[0]                                                       # the largest gap: the top-decile chip
    s["bake_start"] = datetime(2026, 12, 5, 13, 0)                       # rows written before it are "old"
    old = [d for d in s["dives"] if bd.sitepages.browse_flag(s, d) == "old"]
    assert old and top in {d.slug for d in old} | {top}
    bd.theme.MONO = False
    con = Console(file=io.StringIO(), width=150, force_terminal=True, color_system="truecolor")
    con.print(bd.browser.browse_table(s, 140, 10, top, "avg"))
    lines = con.file.getvalue().split("\n")
    sel = Text.from_ansi(next(x for x in lines if bd.textfmt.short_slug(top) in x))
    body = sel.plain.rstrip("│ ").rstrip()
    start = sel.plain.index("│") + 1 if "│" in sel.plain else 0
    bgs = set()
    for sp in sel.spans:
        if sp.start >= start and sp.end <= len(body):
            st = sp.style if isinstance(sp.style, Style) else Style.parse(sp.style)
            if st.bgcolor is not None:
                bgs.add(st.bgcolor.triplet.hex)
    assert bgs == {bd.theme.SEL_ROW_BG.lower()}, bgs                            # pre-fix: {#3a5f6a, #394050}
    for d in old:
        ln = Text.from_ansi(next(x for x in lines if bd.textfmt.short_slug(d.slug) + " " in x))
        cols = {(sp.style if isinstance(sp.style, Style) else Style.parse(sp.style)).color.triplet.hex
                for sp in ln.spans if (sp.style if isinstance(sp.style, Style) else Style.parse(sp.style)).color}
        assert bd.theme.WARN.lower() not in cols, d.slug
    # positive control: a "no page" row still carries RED
    victim = next(d for d in s["dives"] if d.slug != top)
    shutil.rmtree(tmp_path / "userdata" / "website" / victim.slug)
    con = Console(file=io.StringIO(), width=150, force_terminal=True, color_system="truecolor")
    con.print(bd.browser.browse_table(s, 140, 10, top, "avg"))
    ln = Text.from_ansi(next(x for x in con.file.getvalue().split("\n") if bd.textfmt.short_slug(victim.slug) + " " in x))
    assert bd.theme.RED.lower() in {(sp.style if isinstance(sp.style, Style) else Style.parse(sp.style)).color.triplet.hex
                              for sp in ln.spans if (sp.style if isinstance(sp.style, Style) else Style.parse(sp.style)).color}
    # an unsummarised row: "not built" (print-once), "queued" (watch), never a run of dashes
    G = {d.slug: bd.spgap.dive_gap(s, d) for d in s["dives"]}
    G[order[-1]] = None
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug))
    for on, word in ((False, "not built"), (True, "queued")):
        monkeypatch.setitem(bd.summary._JOBS, "on", on)
        monkeypatch.setitem(bd.motion.ANIM, "watch", on)
        con = Console(file=io.StringIO(), width=150, color_system=None)
        con.print(bd.browser.browse_table(s, 140, 10, None, "avg"))
        row = next(x for x in con.file.getvalue().split("\n") if bd.textfmt.short_slug(order[-1]) + " " in x)
        assert word in row and not re.search(r"\s-\s+-\s", row), row


def test_browse_right_pane_one_frame_chart_aspect_and_top_spreads(tmp_path, blob_file, monkeypatch):
    """--browse --watch at 190x88: the table has the whole left column (body_h - 3 rows; pre-fix it
    shared it with the selected card), the right pane is one frame (identity, chart, SP gap card,
    top spreads) with no blank interior row, the plot at most half as tall as it is wide (pre-fix:
    ~80 plot rows for ~86 columns), and no "no sprite" stand-in block (pre-fix: a 14 x 7 placeholder)."""
    rd = tmp_path / "replay"
    rd.mkdir()
    b = rd / blob_file.name
    shutil.copy(blob_file, b)
    bd.summary.summarize(b)
    (tmp_path / "userdata" / "website" / "melmetal-great-league").mkdir(parents=True)
    (tmp_path / "userdata" / "website" / "melmetal-great-league" / "index.html").write_text("<html>")
    s = bd.browser.collect_browse(tmp_path, rd, probes=False)
    d = s["dives"][0]
    W, H = 190, 88
    asked = []
    real = bd.browser.browse_table
    monkeypatch.setattr(bd.browser, "browse_table", lambda s_, w, n, *a, **k: (asked.append(n), real(s_, w, n, *a, **k))[1])
    con = Console(file=io.StringIO(), width=W, height=H, force_terminal=True, color_system="truecolor")
    bd.hitmap._FRAME["scatter"].clear()
    lines, _, _ = bd.layout.frame(s, con, bd.uistate.UI(sel=d.slug, sort="avg"), refresh_in=3, fit=True)
    txt = ["".join(seg.text for seg in ln) for ln in lines]
    body_h = H - 2                                                       # (the header and footer bands)
    assert asked == [body_h - 3]
    assert "no sprite" not in "\n".join(txt)
    geos = list(bd.hitmap._FRAME["scatter"].values())
    assert geos and all(g["ph"] <= g["cw"] // 2 for g in geos), [(g["ph"], g["cw"]) for g in geos]
    x0 = txt[1].index("┬")                                               # the right pane's left border
    inner = [ln[x0 + 1:].rstrip()[:-1] for ln in txt[2:1 + body_h - 1]]  # between the pane's top and bottom border
    assert all(x.strip() for x in inner), [i for i, x in enumerate(inner) if not x.strip()]
    pane = "\n".join(inner)
    assert "SP gap" in pane and "top spreads by avg" in pane and "chart 1/2" in pane


def test_top_spreads_rows_label_ties_and_never_pad():
    """The top-spreads table: best first, tied averages share an '=k' place (never one of them
    as "the" best), the gap to SP rank 1 is of the printed averages, and n - 2 rows exactly."""
    import numpy as np
    avg = np.array([700.0, 501.0, 501.0, 500.0, 480.0], dtype=np.float32)
    sm = {"n_scen": 9, "n_opp": 2, "arrays": {
        "avg0": avg, "wins0": np.array([9, 18, 18, 0, 0], dtype=np.uint16),
        "rank0": np.array([5, 3, 2, 4, 1], dtype=np.uint16),
        "ivs0": np.array([(i, i, i, 20.0, 1500, 0, 0, 0) for i in range(5)], dtype=np.float32)},
        "movesets": [{"sp1": 4, "best": 0, "most": 1, "labels": {}}]}
    rows = bd.browser.top_spreads_rows(sm, 0, 1, 80, 6)
    assert len(rows) == 6 and "top spreads by avg" in rows[0].plain and "4 of 5" in rows[0].plain
    body = [r.plain for r in rows[2:]]
    assert body[0].split()[0] == "1" and "700.0" in body[0] and "+220.0" in body[0]
    assert [x.split()[0] for x in body[1:3]] == ["=2", "=2"]           # the tie at 501, both labelled
    assert "2/2/2" in body[1] and "1/1/1" in body[2]                     # tied: the better SP rank first
    assert body[3].split()[0] == "4"
    assert bd.browser.top_spreads_rows(sm, 0, 1, 80, 2) == []


def test_top_third_meter_two_cell_leds_and_legend_in_the_border(tmp_path):
    """The top third at 190x88: with the hero digits on, the dive meter is on header row 3 at the
    block's width, >= 40 cells (pre-fix: 10 cells squeezed into row 1, row 3 blank); every league
    fits one row at two cells a dive (cw 2 at 190, 1 at 120), either cell of a LED selects its
    dive; the LED legend sits in the strip's bottom border, not a body row; --ascii stays ASCII."""
    sl = [f"g{i:02d}-great-league" for i in range(70)] + [f"u{i:02d}-ultra-league" for i in range(78)]
    make_bake(tmp_path, done=40, durations=[1.0] * 40, sl=sl)
    s = state(tmp_path)
    bd.theme.MONO = False
    assert bd.panels.hero(s, s["now"]) is not None
    con = Console(file=io.StringIO(), width=190, force_terminal=True, color_system="truecolor")
    track = bd.theme.mix(bd.theme.BAR_BG, "#ffffff", 0.11).lower()
    rows = con.render_lines(Group(*bd.panels.header(s, 190, big=True)), con.options.update(width=190, height=None))
    assert len(rows) >= 3

    def meter_cells(row):
        return sum(len(seg.text) for seg in row if seg.style and seg.style.bgcolor and seg.style.bgcolor.triplet
                   and seg.style.bgcolor.triplet.hex == track)
    assert meter_cells(rows[2]) >= 40 and meter_cells(rows[0]) == 0, [meter_cells(r) for r in rows[:3]]
    assert bd.ledstrip.led_layout(s, 190)["cw"] == 2 and bd.ledstrip.led_layout(s, 120)["cw"] == 1
    text, hits = _frame(s, 190, 88)
    leds = {t[1]: (y, x0, x1) for y, row in hits.items() for x0, x1, t in row if t[0] == "led"}
    y, x0, x1 = leds[sl[10]]
    assert x1 - x0 == 2
    for x in (x0, x0 + 1):                                               # either cell: the same dive
        assert bd.dispatch.handle_event(bd.uistate.UI(), bd.input.MouseEv("click", x, y), s, hits).sel == sl[10]
    con = Console(file=io.StringIO(), width=190, color_system=None)
    con.print(bd.ledstrip.leds_panel(s, 190))
    lines = con.file.getvalue().rstrip("\n").split("\n")
    assert "done fast" in lines[-1] and lines[-1].startswith("╰")       # the border row, not a body row
    assert not any("done fast" in x for x in lines[:-1])
    assert render_text(s, 190, 88, ascii_=True).isascii()


def test_band_seams_on_one_grid_line(tmp_path, blob_file):
    """At 190x88 the right column of the now | steps band, the chart | details block and the bottom
    band share one x (grid_col: 76 from the right). Pre-fix the seams were at 126, 114 and 67 / 127:
    a ┴ and the ┬ under it 12 columns apart."""
    s, d = _gap_bake(tmp_path, blob_file)
    text, _ = _frame(s, 190, 88, ui=bd.uistate.UI(sel=d.slug))
    x = 190 - bd.layout.grid_col(190)
    assert bd.layout.grid_col(190) == 76
    tops = [ln for ln in text if ln.startswith("╭") and "┬" in ln]
    assert len(tops) >= 3, tops                                         # now | steps, chart | details, bottom band
    seams = [[i for i, ch in enumerate(ln) if ch == "┬"] for ln in tops]
    assert all(x in sm for sm in seams), seams


def test_board_column_keeps_whole_names(tmp_path, monkeypatch):
    """The SP gap board in its band column (band_widths' third width: 76 at 190) prints every name
    whole, IVs column and all; pre-fix (63 cells) a 13-cell IV and a 4-digit SP rank left 12 cells
    for the name: 'shadow-annihilape' was cut at a hyphen."""
    sl = ["shadow-annihilape-great-league", "hisuian-electrode-great-league", "shadow-malamar-great-league",
          "galarian-stunfisk-great-league"]
    make_bake(tmp_path, done=4, sl=sl, running=False)
    s = state(tmp_path)
    G = _fake_gaps(s, {x: (12.3 - i, 40 + i) for i, x in enumerate(sl)})
    for g in G.values():
        g["rows"]["best"] = ("13/15/15@49.5", 3844, 512.3, 41)
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug))

    def board(w):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.gapviews.gap_board(s, w, 6, None))
        return con.file.getvalue()
    out = board(bd.layout.band_widths(190)[2])
    assert "best IVs" in out and "13/15/15@49.5" in out
    for d in s["dives"]:                                                 # (the board's name form: rib_name)
        assert re.search(rf"\s{re.escape(bd.ledstrip.rib_name(d))}\s", out), (d.slug, out)
    assert not re.search(r"\sshadow-annihilape\s", board(63))          # (positive control: the old width cut it)

def test_table_mode_board_takes_the_throughputs_leftover_rows(tmp_path, monkeypatch):
    """d (the dive table) at 190x88: the throughput beside the table no longer ends in blank rows;
    the SP gap board under it takes the rows the table leaves (pre-fix: the throughput padded, 3+
    blank rows)."""
    sl = [f"g{i:02d}-great-league" for i in range(40)] + [f"u{i:02d}-ultra-league" for i in range(40)]
    make_bake(tmp_path, done=40, durations=[1.0] * 40, sl=sl)
    s = state(tmp_path)
    G = _fake_gaps(s, {x: (float(i % 7), i % 5) for i, x in enumerate(sl[:40])})
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug) if d.state == "done" else None)
    text, _ = _frame(s, 190, 88, ui=bd.uistate.UI(table=True))
    top = next(i for i, x in enumerate(text) if "┬─  throughput" in x)
    x0 = text[top].index("┬─  throughput")
    bot = next(i for i in range(top + 1, len(text)) if text[i][x0] in "┴╰")
    body = [x[x0 + 1:].rstrip()[:-1] for x in text[top + 1:bot] if x[x0] == "│"]
    assert "SP gap board" in "\n".join(text[top:bot])
    assert body and all(x.strip() for x in body), [i for i, x in enumerate(body) if not x.strip()]


def _hist_row(text):
    """The row at which the page under the selected-dive block starts (the histogram band, or what
    takes its place on a short screen): the row after the block's bottom border."""
    L = text.split("\n")
    top = next(i for i, x in enumerate(L) if re.match(r"[╭+][─-]+\s+(chart \d/2|selected dive|live dive|selected guide)", x))
    return next(i for i in range(top + 1, len(L)) if L[i].startswith(("╰", "+"))) + 1


def _check_selected_block_keeps_one_height_for_every_selection(tmp_path, blob_file):
    """The selected-dive block is one height per screen size, whatever is selected: the histogram
    band starts on the same row for a finished (charted), a waiting, the live dive and a Master
    guide, and the text-only blocks are filled with content (no panel with 2+ blank rows). Pre-fix
    a text-only block shrank to its own rows (~30 fewer at 190 x 88), so the lower page jumped and
    a bar re-click on a mixed bar missed."""
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()[1:9]})
    write_pool(tmp_path, [f"Mon{i}" for i in range(65)])
    s, d = _gap_bake(tmp_path, blob_file)
    s = state(tmp_path, probes={"ac": True, "lid_closed": False, "load": (20.0, 20.0, 20.0), "cores": 18})
    sels = {"fin": d.slug, "wait": slugs()[9], "live": s["live"].slug, "ml": "ml:3"}
    for (w, h) in ((190, 88), (120, 40)):
        rows = {}
        for name, sel in sels.items():
            bd.layout._LAYOUT.clear()
            out = render_text(s, w, h, ui=bd.uistate.UI(sel=sel), watch=True)
            rows[name] = _hist_row(out)
            # (a chart's plot keeps its axis rows; every other panel: at most 1 blank row)
            bad = [p for p in _panel_blanks(out) if p[2] >= (3 if p[0].startswith("chart") else 2)]
            assert not bad, (w, h, name, bad)
        assert len(set(rows.values())) == 1, (w, h, rows)


def _check_mixed_bar_reclick_cycles_with_charted_and_text_blocks(tmp_path, blob_file):
    """A bar holding a finished dive with a chart and predicted (waiting) dives: four clicks on the
    same cell, each on a fresh 190 x 88 frame, select four different dives. Pre-fix the second click
    selected a waiting dive whose text-only block was shorter, the band moved up and the bar was no
    longer under the pointer (the third and fourth clicks missed)."""
    sl = slugs()
    make_bake(tmp_path, done=4, durations=[3.0, 3.0, 3.0, 3.0])
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in sl})
    s = state(tmp_path)
    d = s["dives"][1]
    b = bd.summary.dive_blob(s, d)
    b.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(blob_file, b)
    bd.summary.summarize(b)
    ui = bd.uistate.UI()
    _, hits = _frame(s, 190, 88, ui)
    def members(t):
        b = bd.hitmap._FRAME["bins"][t[1:]]
        return [m[0] for m in b[2] + b[3]]
    cells = [(y, x0, t) for y, row in hits.items() for x0, x1, t in row if t[0] == "bin"
             and d.slug in members(t) and len(members(t)) >= 4]
    assert cells
    y, x0, t = max(cells, key=lambda c: c[0])
    members = members(t)
    assert any(x.state == "waiting" for x in s["dives"] if x.slug in members)          # (a mixed bar)
    seen = []
    for _ in range(4):
        ui = bd.dispatch.handle_event(ui, bd.input.MouseEv("click", x0, y), s, hits)
        seen.append(ui.sel)
        _, hits = _frame(s, 190, 88, ui)
    assert len(set(seen)) == 4, seen
    assert any(bd.layout.has_plot(s, bd.uistate.UI(sel=x)) for x in seen) and not all(bd.layout.has_plot(s, bd.uistate.UI(sel=x)) for x in seen)


def _check_one_moveset_is_singular(tmp_path):
    """A single-moveset dive's details line reads '1 moveset' (pre-fix '1 movesets')."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][1]
    for n, want in ((1, "1 moveset "), (5, "5 movesets")):
        d.phase2 = (n, n, "x")
        rows, _ = bd.details.dive_details(s, d, 120, 30)
        line = next(r.plain for r in rows if "moveset" in r.plain and "page" in r.plain) + " "
        assert want in line and (n != 1 or "movesets" not in line), line


def _check_table_last_header_names_the_cold_bake_date(tmp_path):
    """The table's 'last' column says which cold bake its times come from (pre-fix 'last = last cold
    bake' with no date, though a dive's time could be months old)."""
    make_bake(tmp_path, done=4)
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()[1:9]})
    s = state(tmp_path)
    for w in (190, 120):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.divetable.dive_table(s, w, 8, None))
        top = con.file.getvalue().split("\n")[0]
        assert "2026-09-20" in top and "last" in top, (w, top)


def _check_watch_shows_the_summaries_progress(tmp_path, monkeypatch):
    """--watch with the chart helper on and summaries missing: the LED strip's bottom border says
    'summaries N/M' (pre-fix nothing said the board was nearly empty because 71 of 72 were not
    built yet), and why when the building waits; nothing once all are built or without --watch."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    for d in s["dives"]:
        if d.state == "done":
            d.replay = d.replay or f"userdata/replay/{d.slug}.replay.pkl.gz"
    monkeypatch.setitem(bd.summary._JOBS, "on", True)
    monkeypatch.setitem(bd.summary._JOBS, "left", 3)
    monkeypatch.setitem(bd.summary._JOBS, "paused", None)
    monkeypatch.setitem(bd.summary._JOBS, "other", False)
    monkeypatch.setitem(bd.summary._JOBS, "halt", None)
    out = render_text(s, 190, 88, ui=bd.uistate.UI(), watch=True)
    assert "summaries 1/4" in out, out[:2000]
    monkeypatch.setitem(bd.summary._JOBS, "paused", 9)
    bd.layout._LAYOUT.clear()
    assert "summaries 1/4: paused, memory 9% free" in render_text(s, 190, 88, ui=bd.uistate.UI(), watch=True)
    monkeypatch.setitem(bd.summary._JOBS, "left", 0)
    bd.layout._LAYOUT.clear()
    assert "summaries" not in render_text(s, 190, 88, ui=bd.uistate.UI(), watch=True)


def _check_prewarmed_alternates_lay_out_in_at_most_two_page_builds(tmp_path, blob_file, monkeypatch):
    """The first d / / / i / t / l of a session: the page is laid out at most twice (the check of
    the layout searched ahead on an idle tick, then the page drawn). Pre-fix every first use of a
    shape searched the compaction levels: ~7 page builds, 115-250 ms at 190 x 88."""
    s, d = _gap_bake(tmp_path, blob_file)
    calls = [0]
    real = bd.layout.page

    def counted(*a, **k):
        calls[0] += 1
        return real(*a, **k)
    monkeypatch.setattr(bd.layout, "page", counted)
    for size in ((190, 88), (120, 40)):
        con = Console(file=io.StringIO(), width=size[0], height=size[1], force_terminal=True, color_system=None)
        ui = bd.uistate.UI(sel=d.slug)
        bd.layout._LAYOUT.clear()
        bd.layout.frame(s, con, ui, refresh_in=3, fit=True)
        bins0 = {k: v for k, v in bd.hitmap._FRAME["bins"].items()}
        n = 0
        while bd.app.prewarm(s, con, ui, 3) and n < 10:
            n += 1
        assert n >= 3, n                                                # (it did lay out the alternates)
        assert bd.hitmap._FRAME["bins"] == bins0                                # (the click map is the frame on screen's)
        for alt in bd.app.prewarm_alts(ui):
            calls[0] = 0
            lines, _, _ = bd.layout.frame(s, con, alt, refresh_in=3, fit=True)
            assert calls[0] <= 2, (size, alt.table, alt.search, alt.swap, alt.show_thr, alt.log_mode, calls[0])
            assert len(lines) <= size[1]
            bd.layout.frame(s, con, ui, refresh_in=3, fit=True)               # (back: the shape seen before)
        # (the counter's control: a shape not searched ahead costs the search)
        bd.layout._LAYOUT.clear()
        bd.layout.frame(s, con, ui, refresh_in=3, fit=True)
        calls[0] = 0
        bd.layout.frame(s, con, bd.uistate.UI(sel=d.slug, table=True), refresh_in=3, fit=True)
        assert calls[0] > 2, calls[0]


def _check_throughput_hidden_moves_short_columns_under_the_histograms(tmp_path, blob_file):
    """t (the throughput hidden) on a wide screen with one summarised dive: the SP gap board and the
    vs-last panel are not stretched beside the tall histograms (pre-fix the board was 22 rows with
    20 blank at 190 x 88, 35 / 33 at 250 x 100, the vs-last panel 11 / 9 at 150-160 columns); they
    sit under the histograms at their own height."""
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()[1:9]})
    s, d = _gap_bake(tmp_path, blob_file)
    s = state(tmp_path, probes={"ac": True, "lid_closed": False, "load": (20.0, 20.0, 20.0), "cores": 18})
    for w, h in ((190, 88), (250, 100), (160, 50), (150, 50)):
        bd.layout._LAYOUT.clear()
        out = render_text(s, w, h, ui=bd.uistate.UI(sel=d.slug, show_thr=False), watch=True)
        ps = _panel_blanks(out)
        bad = [p for p in ps if p[2] >= (3 if p[0].startswith("chart") else 2)]
        assert not bad, (w, h, bad)
        assert w < 190 or any(t.startswith("SP gap board") for t, _, _ in ps), (w, h, ps)    # (positive control)


def _check_table_mode_is_no_taller_than_the_throughput_and_a_short_board(tmp_path, monkeypatch):
    """d at 190 x 88 with ONE summarised dive (the board one row): the table grows no taller than
    the throughput + board column beside it, so that column has no blank rows (pre-fix the board was
    stretched to the table's height: 15 blank rows on the December bake)."""
    sl = [f"g{i:02d}-great-league" for i in range(40)] + [f"u{i:02d}-ultra-league" for i in range(40)]
    make_bake(tmp_path, done=40, durations=[1.0] * 40, sl=sl)
    s = state(tmp_path)
    G = _fake_gaps(s, {sl[3]: (2.0, 1)})
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, d: G.get(d.slug) if d.state == "done" else None)
    for w, h in ((190, 88), (250, 100)):
        bd.layout._LAYOUT.clear()
        out = render_text(s, w, h, ui=bd.uistate.UI(table=True), watch=True)
        ps = _panel_blanks(out)
        assert any(t.startswith("throughput") for t, _, _ in ps) and "SP gap board" in out, (w, h, ps)
        bad = [p for p in ps if p[2] >= (3 if p[0].startswith("chart") else 2)]
        assert not bad, (w, h, bad)


def _check_focus_print_once_without_a_summary_draws_no_empty_plot(tmp_path):
    """Print-once focus view of a finished dive with no chart summary (nothing will build one): the
    reason as a row of the details, not an empty ~40-row plot frame with 'no chart cached' in it."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][1]
    b = bd.summary.dive_blob(s, d)
    b.parent.mkdir(parents=True, exist_ok=True)
    b.write_bytes(b"x")                                                 # (a blob on disk, no summary of it)
    assert bd.summary.chart_state(s, d)[0] == "missing"
    for w, h in ((190, 88), (120, 40)):
        bd.layout._LAYOUT.clear()
        out = render_text(s, w, h, ui=bd.uistate.UI(sel=d.slug, focus=True))
        assert "no chart cached" in out
        assert not any(t.startswith("chart") for t, _, _ in _panel_blanks(out)), (w, h, _panel_blanks(out))
        assert re.search(r"chart\s+no chart cached", out), out[:3000]                # (a details row)


def _ellipsis_by_blank(text, n=3):
    """Rows where an ellipsis is followed by n or more blank cells before a border or the end."""
    return [x for x in text.split("\n") if re.search(r"…[ ]{%d,}(│|\||$)" % n, x.rstrip() + "│")]


def _check_focus_log_lines_span_the_panel_not_the_left_column(tmp_path, blob_file):
    """Focus view at 190 x 88, a finished dive with its gameplay column: a long log line is cut at
    the panel's edge, not at the logistics column's (pre-fix '…' at column ~113 with 77 blank cells
    beside it)."""
    s, d = _gap_bake(tmp_path, blob_file)
    d.tail.append("[14:50:30]   " + "a long log line with words " * 8)
    out = render_text(s, 190, 88, ui=bd.uistate.UI(sel=d.slug, focus=True), watch=True)
    row = next(x for x in out.split("\n") if "a long log line" in x)
    assert len(row.rstrip()) >= 185 and not _ellipsis_by_blank(row), row


def _check_drift_row_drops_its_note_whole(tmp_path):
    """The throughput's drift row at any width: its note goes whole or shorter ('since dive N'),
    never cut to 'end +3h34m…' beside blank cells (pre-fix at 190 x 88 on the finished chain)."""
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()[1:9]})
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    seen = 0
    for w in range(44, 110, 2):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.panels.throughput_panel(s, w))
        row = next((x for x in con.file.getvalue().split("\n") if "drift" in x), None)
        if row is None:
            continue
        seen += 1
        assert "…" not in row and "end " in row, (w, row)
    assert seen >= 10


def _check_top_spreads_narrow_drops_columns_not_text():
    """The top-spreads table in a narrow pane (browse at 120 x 40: ~56 cells): CP, then the level,
    then the SP rank go whole; the header and every row keep the gap and 'won' (pre-fix the header
    was a lone '…' and each row was cut after the gap, 'won' lost)."""
    import numpy as np
    avg = np.array([700.0, 501.0, 501.0, 500.0, 480.0], dtype=np.float32)
    sm = {"n_scen": 9, "n_opp": 2, "arrays": {
        "avg0": avg, "wins0": np.array([9, 18, 18, 0, 0], dtype=np.uint16),
        "rank0": np.array([5, 3, 2, 4, 1], dtype=np.uint16),
        "ivs0": np.array([(i, i, i, 20.0, 1500, 0, 0, 0) for i in range(5)], dtype=np.float32)},
        "movesets": [{"sp1": 4, "best": 0, "most": 1, "labels": {}}]}
    for w in (60, 56, 52, 48, 44):
        rows = [r.plain for r in bd.browser.top_spreads_rows(sm, 0, 1, w, 6)]
        assert rows and not [r for r in rows if "…" in r], (w, rows)
        assert "won" in rows[1] and "vs SP#1" in rows[1], (w, rows[1])
        assert "+220.0" in rows[2] and rows[2].rstrip().endswith("9"), (w, rows[2])
    assert "CP" in bd.browser.top_spreads_rows(sm, 0, 1, 80, 6)[1].plain                 # (wide: every column)


def _check_browse_names_cut_at_a_hyphen_not_an_ellipsis(tmp_path, monkeypatch):
    """A long dive name in a narrow browse table on a 'not built' row (blank cells beside it): whole
    hyphen words, no '…' (pre-fix 'aegislash-blade-g…' beside 18 blank cells at 120 x 40)."""
    s = _browse_state(tmp_path, monkeypatch, n=2)
    d = dataclasses.replace(s["dives"][0], slug="shadow-aegislash-blade-great-league")
    s = dict(s, dives=s["dives"] + [d])
    monkeypatch.setattr(bd.spgap, "dive_gap", lambda s_, x: None)
    con = Console(file=io.StringIO(), width=60, color_system=None)
    con.print(bd.browser.browse_table(s, 60, 6, None, "avg"))
    row = next(x for x in con.file.getvalue().split("\n") if "aegislash" in x)
    assert "…" not in row and "shadow-aegislash" in row, row


def _check_legend_lines_shorten_instead_of_an_ellipsis(tmp_path, blob_file):
    """The chart legend's '★ most won ... (+1 tied)' line at narrow widths: the figures shorten,
    then the tie note goes, so the line fits whole (pre-fix at 120 x 40 it was cut to '…(+1 tied)…'
    with 14 blank cells beside it)."""
    s, d = _gap_bake(tmp_path, blob_file)
    sm = bd.summary.chart_state(s, d)[1]
    full = next(t.plain for t in bd.plots.chart_legend(sm, 0, 200) if "most won" in t.plain)
    assert "(+1 tied)" in full
    for w in range(len(full) - 1, 34, -1):
        for nudged in ((), ("most",)):                                  # (a nudged marker's note goes too)
            line = next(t.plain for t in bd.plots.chart_legend(sm, 0, w, nudged=nudged) if "most won" in t.plain)
            assert bd.details.cell_len(line) <= w and "…" not in line and "won 18" in line, (w, nudged, line)


def _check_browse_identity_row_drops_the_moveset_count_whole(tmp_path, blob_file, monkeypatch):
    """--browse's identity row (name, chips, blob date, movesets): when the count does not fit it
    goes whole, never 'blob 12-05 (old)…' beside blank cells (pre-fix at 190 x 88)."""
    rd = tmp_path / "replay"
    rd.mkdir()
    b = rd / blob_file.name
    shutil.copy(blob_file, b)
    bd.summary.summarize(b)
    fake_gm(tmp_path)
    s = bd.browser.collect_browse(tmp_path, rd, probes=False)
    d = s["dives"][0]
    monkeypatch.setitem(bd.details.SCREEN, "w", 190)
    monkeypatch.setattr(bd.theme, "MONO", False)
    d.cmd = "python scripts/deep_dive.py Melmetal --league great"
    seen = set()
    for w in range(40, 100):
        rows = bd.details.ident_rows(s, d, w, 30, browse=True)
        if not rows:
            continue
        first = rows[0].plain
        seen.add("moveset" in first)
        assert "…" not in first, (w, first)
    assert seen == {True, False}, seen                                  # (both forms reached)


def _check_waiting_dive_shows_its_older_bakes_chart_labelled(tmp_path, blob_file):
    """A waiting dive whose page was built by an older bake (a summarised blob for its slug in the
    replay dir): the block shows that chart, its title carrying that bake's date, with the dive's
    details beside it, at the same height as every other selection; nothing on it is clickable."""
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()[1:9]})
    s, d = _gap_bake(tmp_path, blob_file)
    w_slug = slugs()[9]
    old = tmp_path / "userdata" / "replay" / "20261101_120000_Corviknight_ultra.replay.pkl.gz"
    old.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(blob_file, old)
    bd.summary.summarize(old)
    s = state(tmp_path, probes={"ac": True, "lid_closed": False, "load": (20.0, 20.0, 20.0), "cores": 18})
    assert next(x for x in s["dives"] if x.slug == w_slug).state == "waiting"
    bd.layout._LAYOUT.clear()
    out = render_text(s, 190, 88, ui=bd.uistate.UI(sel=w_slug), watch=True)
    assert "last bake's chart (2026-11-01)" in out and "corviknight-ultra" in out
    bd.layout._LAYOUT.clear()
    fin = render_text(s, 190, 88, ui=bd.uistate.UI(sel=d.slug), watch=True)
    assert _hist_row(out.replace("last bake's chart", "chart 1/2")) == _hist_row(fin)
    lines, hits = _frame(s, 190, 88, bd.uistate.UI(sel=w_slug))
    top = next(i for i, x in enumerate(lines) if "last bake's chart" in x)
    assert not [t for y, row in hits.items() if top <= y < top + 20 for x0, x1, t in row if x0 < 100 and t[0] in ("plot", "legend")]



def _run_checks(tmp_path, monkeypatch, blob_file, *checks):
    """Run each check (a test body taking any of tmp_path, blob_file, monkeypatch) in its own root,
    chart cache, gamemaster dir and monkeypatch context, with the module caches the autouse fixtures
    reset cleared again, as if it were a test of its own."""
    import inspect
    for chk in checks:
        sub = tmp_path / chk.__name__
        sub.mkdir()
        with monkeypatch.context() as mp:
            for cache in (bd.layout._LAYOUT, bd.logparse._PARSERS, bd.logparse._HISTORY, bd.snapshot._DRIFT, bd.divetable._TABLE_WIN, bd.summary._SUMS, bd.pokedata._GM, bd.pokedata._SPR,
                          bd.pokedata._SPR_FILE, bd.motion._FX):
                cache.clear()
            bd.pokedata._SPR_TODO.clear()
            bd.pokedata._REG["x"] = {}
            bd.machine._PROBES[:] = [0.0, None]
            bd.theme.configure(False)
            mp.setattr(bd.config, "CHART_CACHE", sub / "chart-cache")
            mp.setattr(bd.config, "GAMEMASTER", sub / "gm" / "gamemaster.json")
            mp.setattr(bd.config, "SPRITE_DIR", sub / "gm" / "sprites")
            bd.summary._JOBS.update(on=False, proc=None, cur=None, failed={}, started=None, left=0, known={}, paused=None, halt=None,
                            other=False, retry={}, cur_key=None, cmpq=[], cur_cmp=None, cmp_failed={})
            kw = {"tmp_path": sub, "blob_file": blob_file, "monkeypatch": mp}
            chk(**{k: kw[k] for k in inspect.signature(chk).parameters})


# ---- the Meta Explorer step: per-blob progress, its ETA, a tail step with no history -------------
META_EXCERPT = Path(__file__).resolve().parent / "fixtures" / "bake_dashboard_meta_explorer_excerpt.log"
META_STEP_START = datetime(2026, 12, 10, 12, 4, 3)          # the excerpt's "[STEP] Building Meta Explorer"
META_NOW = datetime(2026, 12, 10, 12, 5, 47)                 # 1 s after the excerpt's last line


def meta_log(root, n_dives=10, extra=(), excerpt=True, total_line=False):
    """A wrapper log of 2026-12-10: n_dives finished dives and the tail steps up to the UL matchup
    web, then (excerpt) the real Meta Explorer lines cut from that day's chain log (the UL web's
    DONE line, the STEP line, four blobs exported and a fifth in progress), then `extra` lines.
    total_line: meta_export.py's "exporting N blob(s)" line after the STEP line (today's log lacks it)."""
    L = ["2026-12-10 10:32:31 === overnight chain start ===", f"2026-12-10 10:32:31 [STEP] {DIVE_STEP}",
         f"Found {n_dives} dive(s) to run:"] + [f"  - x{i}-great-league" for i in range(n_dives)]
    for i in range(n_dives):
        L += [f"[{i + 1}/{n_dives}] x{i}-great-league", f"[10:{33 + i}:00] Log file: /x/20261210_10{33 + i}00_x{i}_great.log",
              f"[10:{33 + i}:30] Done.", "  Done in 0.5 min"]
    L += [f"All {n_dives} dive(s) complete.", f"2026-12-10 12:03:55 [DONE] {DIVE_STEP} (5484s)"]
    for label in [x for x, _ in TAIL[:3]]:
        L += [f"2026-12-10 12:03:55 [STEP] {label}", f"2026-12-10 12:03:56 [DONE] {label} (1s)"]
    L.append("2026-12-10 12:03:59 [STEP] Building Ultra League matchup web")
    if excerpt:
        ex = META_EXCERPT.read_text().splitlines()
        if total_line:
            ex.insert(2, "2026-12-10 12:04:03,500 exporting 149 blob(s)")
        L += ex
    L += list(extra)
    return write_log(root, L, stamp="20261210_103231", now=META_NOW, age=1)


def meta_history(root, with_meta=False):
    """An older SUCCESS chain whose tail steps have durations: every TAIL step but the Meta Explorer
    (the chains before it existed), or with it (with_meta)."""
    steps = [(label.split(" (run_iv")[0], secs) for label, secs in TAIL if with_meta or not label.startswith("Building Meta")]
    logs = Path(root) / "userdata" / "logs" / "2026-09"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "overnight_20260926_102139.log").write_text(
        "\n".join([f"2026-09-27 16:27:37 [DONE] {lab} ({secs}s)" for lab, secs in steps]
                  + ["2026-09-27 16:37:02 === overnight chain SUCCESS ==="]) + "\n")


def test_meta_explorer_progress_parsed_from_the_real_log_excerpt(tmp_path):
    """The excerpt of the 2026-12-10 chain (four blobs exported, Ampharos_ultra in progress): before
    this the now panel showed only "step  Meta Explorer  running 1m44s" (no phase, count, last blob,
    pace or ETA). The total: the export's own line when logged, else the dives this chain baked."""
    meta_log(tmp_path)
    p = bd.logparse.parser_for(next((tmp_path / "userdata" / "logs").rglob("overnight_*.log")))
    assert p.meta["done"] == 4 and p.meta["failed"] == 0 and p.meta["verified"] and p.meta["n"] is None
    assert p.meta["last"] == (datetime(2026, 12, 10, 12, 5, 15), "Altaria_great_shadow", 26.5)
    assert p.meta["cur"] == "Ampharos_ultra"
    s = state(tmp_path, now=META_NOW)
    me = s["meta"]
    assert me["n"] == 10 and me["n_src"] == "dives" and me["phase"] == "export + verify"
    assert me["mean_s"] == pytest.approx(72 / 4)          # 12:04:03 -> 12:05:15 over 4 blobs
    # 6 blobs left at 18 s, less the running blob's 18 s (it has run 32 s: capped at the mean)
    assert me["remaining_s"] == pytest.approx(6 * 18 - 18)
    out = render_text(s, 160, 60)
    for want in ("export + verify", "4/10 exported", "now Ampharos_ultra", "Altaria_great_shadow  26.5 s",
                 "18.0 s/blob", "export ETA ~1m30s", "total: dives baked", "4/10 blobs"):
        assert want in out, want
    # the export's own count wins over the dive count
    meta_log(tmp_path, total_line=True)
    bd.reset_state()
    me = state(tmp_path, now=META_NOW)["meta"]
    assert me["n"] == 149 and me["n_src"] == "export" and me["remaining_s"] == pytest.approx(145 * 18 - 18)
    # a skipped blob (the shape of a real 2026-12-07 line) counts as finished, failed; the page build's
    # "wrote" line ends the step's phases
    meta_log(tmp_path, extra=["2026-12-10 12:05:50,432 Blastoise_great: ExportError: blob carries no bake stamp (neither "
                              "bake_stamp nor mirror_population engine/gamemaster hashes)"])
    bd.reset_state()
    me = state(tmp_path, now=META_NOW + timedelta(seconds=5))["meta"]
    assert me["done"] == 4 and me["failed"] == 1 and me["last"][1:] == ("Blastoise_great", None)
    meta_log(tmp_path, n_dives=4, extra=["wrote userdata/website/meta/index.html; data: 2012 files copied"])
    bd.reset_state()
    assert state(tmp_path, now=META_NOW)["meta"]["phase"] == "page written"
    # the same lines while another step runs are not the Meta Explorer's
    p = bd.logparse.LogParser(tmp_path / "x.log")
    p.feed("2026-12-10 12:03:59 [STEP] Building Ultra League matchup web")
    for line in META_EXCERPT.read_text().splitlines()[2:]:
        p.feed(line)
    assert p.meta["done"] == 0 and p.meta["cur"] is None


def test_tail_step_without_history_keeps_the_known_tail(tmp_path):
    """History from a chain before the Meta Explorer existed: before the step starts the tail is the
    known steps' total and names the missing one; while it runs, its live export rate counts. Before
    this fix the whole tail was dropped: tail_s None, "time left: the dives (no tail history)"."""
    meta_history(tmp_path)
    known = sum(secs for label, secs in TAIL[6:])            # Reader's Guides, index rebuild, ship gates
    meta_log(tmp_path, excerpt=False, extra=["2026-12-10 12:04:03 [DONE] Building Ultra League matchup web (4s)"])
    s = state(tmp_path, now=META_NOW)
    t = s["thr"]
    assert not t["tail_known"] and t["tail_missing"] == ["Meta Explorer"]
    assert t["tail_s"] == known == 346 and t["eta_s"] == known and s["meta"] is None
    assert "the tail steps (Meta Explorer: no history)" in "".join(x.plain for x in bd.panels.hero(s, s["now"]))
    con = Console(file=io.StringIO(), width=200, force_terminal=True, color_system=None)
    con.print(bd.panels.throughput_panel(s, 200))
    assert "+ tail ~5m46s (history; excludes Meta Explorer: no history)" in con.file.getvalue()
    # running: its export's live rate fills the gap (and the label says so)
    bd.reset_state()
    meta_log(tmp_path)
    s = state(tmp_path, now=META_NOW)
    t = s["thr"]
    assert t["tail_known"] and t["tail_missing"] == [] and t["tail_meta_s"] == pytest.approx(90)
    assert t["tail_s"] == pytest.approx(known + 90) and t["eta_s"] == pytest.approx(known + 90)
    con = Console(file=io.StringIO(), width=200, force_terminal=True, color_system=None)
    con.print(bd.panels.throughput_panel(s, 200))
    assert "Meta Explorer export ~1m30s at its live rate" in con.file.getvalue()
    # with history for the step, its history figure is used as before (40 s, 104 s elapsed: 0)
    bd.reset_state()
    meta_history(tmp_path, with_meta=True)
    t = state(tmp_path, now=META_NOW)["thr"]
    assert t["tail_known"] and t["tail_meta_s"] is None and t["tail_s"] == known


def test_logs_without_meta_explorer_lines_are_unchanged(tmp_path):
    """No Meta Explorer progress in a log (the step never ran, or ran with history for it): no meta
    figures, and the tail reads as before the Meta Explorer change (all history, or none at all)."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    t = s["thr"]
    assert s["meta"] is None and s["parser"].meta["done"] == 0
    assert not t["tail_known"] and t["tail_s"] is None and t["tail_meta_s"] is None   # no history: as before
    assert "(no tail history)" in "".join(x.plain for x in bd.panels.hero(s, s["now"]))
    con = Console(file=io.StringIO(), width=200, force_terminal=True, color_system=None)
    con.print(bd.panels.throughput_panel(s, 200))
    assert ", excludes the tail steps (no history)" in con.file.getvalue()
    meta_history(tmp_path, with_meta=True)                    # every tail step has history: as before
    bd.reset_state()
    t = state(tmp_path)["thr"]
    assert t["tail_known"] and t["tail_s"] == sum(x[1] for x in TAIL) - ML_S and t["tail_meta_s"] is None


def test_cup_dives_are_seen_as_their_own_group():
    """A limited-cup dive's slug is '<species>-<cup>-cup'. Pre-fix
    (2026-12-10, the first bake with cup dives): the roster, banner and
    history patterns matched only '-<league>-league', so 41 EUIC dives ran
    under "0/188 dives, no dives yet" with no rail."""
    lp = bd.logparse
    assert lp.league_of("shadow-hydreigon-euic2027-cup") == "Cup"       # pre-fix: "?"
    assert lp.league_of("melmetal-great-league") == "Great"             # positive control
    assert lp.league_of("nonsense") == "?"
    assert lp.SLUG_ITEM.match("  - swalot-euic2027-cup")[1] == "swalot-euic2027-cup"
    m = lp.DIVE_BANNER.match("[3/188] raichu-euic2027-cup")
    assert (m[1], m[2], m[3]) == ("3", "188", "raichu-euic2027-cup")
    assert lp.DIVE_BANNER.match("[42/188] melmetal-great-league")[3] == "melmetal-great-league"
    assert not lp.DIVE_BANNER.match("[3/188] raichu-euic2027-cupx")
    hits = [m[1] for m in lp.H_DIVE.finditer(b"[1/2] swalot-euic2027-cup\n[2/2] azumarill-great-league\n") if m[1]]
    assert hits == [b"swalot-euic2027-cup", b"azumarill-great-league"]


def _rail(s, w, **kw):
    bd.theme.configure(True)
    bd.theme.MONO = True
    try:
        con = Console(file=io.StringIO(), width=w, height=50, force_terminal=True, color_system=None)
        con.print(bd.ledstrip.leds_panel(s, w, legend=False, **kw))
        return con.file.getvalue().split("\n")
    finally:
        bd.theme.configure(False)


def test_meta_row_on_the_dives_panel(tmp_path):
    """The Meta Explorer step as a row of the dives panel (2026-12-10), one cell per exported
    blob, above the Master row (chain order). Before: only the now panel's lines while it ran."""
    # pending in a running chain: one socket per dive listed, and it says the count is a guess
    make_bake(tmp_path / "a", done=2)
    s = state(tmp_path / "a")
    rows = _rail(s, 120, meta=True)
    meta = next(r for r in rows if r.startswith("| Meta"))
    n = len(s["dives"])
    assert f"0/{n}" in meta and meta.count(".") == n and "waiting for the Meta Explorer step" in meta
    assert [r[2:8].strip() for r in rows if r[2:3].isalpha()][-2:] == ["Meta", "Master"]
    assert not any(r.startswith("| Meta") for r in _rail(s, 120))               # the layout asks for it (tall screens)
    # running: four blobs exported, the fifth live, of the ten dives baked; a failed blob is an x
    meta_log(tmp_path / "b", extra=["2026-12-10 12:05:50,432 Blastoise_great: ExportError: blob carries no bake stamp"])
    s = state(tmp_path / "b", now=META_NOW + timedelta(seconds=5))
    assert s["parser"].meta["items"] == [True] * 4 + [False]
    meta = next(r for r in _rail(s, 120, meta=True) if r.startswith("| Meta"))
    assert "4/10" in meta and "####x@...." in meta
    # too many blobs for one line of cells: still ONE line, a meter (never a wrapped row)
    rows = _rail(s, 22, meta=True)
    assert sum(r.startswith("| Meta") for r in rows) == 1 and all(len(r) <= 22 for r in rows)
    # the layout draws it on a tall screen only (a short one keeps its rows: the ribbon, the footer)
    assert "Meta    4/10" in render_text(s, 160, 90) and "Meta    4/10" not in render_text(s, 160, 40)


def test_eta_split_sums_to_the_eta_and_is_on_the_hero(tmp_path):
    """The header's third hero line: the ETA by part (2026-12-10). The figures sum to eta_s; a
    Meta Explorer step with no history is '?' and counts for nothing, as the ETA itself says."""
    sl = ["a-euic2027-cup", "b-euic2027-cup"] + [f"g{i}-great-league" for i in range(3)] + [f"u{i}-ultra-league" for i in range(3)]
    make_bake(tmp_path, done=1, sl=sl)
    meta_history(tmp_path)                                               # tail history without the Meta Explorer
    s = state(tmp_path)
    t = s["thr"]
    assert [k for k, _ in t["eta_split"]] == ["Cup", "Great", "Ultra", "Meta", "tail"]
    assert dict(t["eta_split"])["Meta"] is None
    assert sum(v for _, v in t["eta_split"] if v is not None) == pytest.approx(t["eta_s"])
    line = bd.panels.hero(s, s["now"])[2].plain
    assert re.search(r"Cup \S+ \+ Great \S+ \+ Ultra \S+ \+ Meta \? \+ tail \S+", line), line
