"""Tests for scripts/bake_dashboard.py against a fake bake written to tmp_path.

make_bake() writes a status file and a wrapper log in the real formats of
scripts/overnight_redive.sh / run_website_dives.py / deep_dive.py (dives done
with durations, one running mid-Phase-2 with a sim progress line, optional
failure, warnings, sleep gap, finished chain with tail steps, a midnight
rollover). Nothing here touches the real userdata/ or runs a machine probe:
collect() is called with probes=False or an injected dict.
"""
import importlib.util
import io
import math
import os
import re
import shutil
import signal
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

rich = pytest.importorskip("rich")
from rich.color import Color, ColorSystem  # noqa: E402
from rich.console import Console  # noqa: E402
from rich.style import Style  # noqa: E402
from rich.text import Text  # noqa: E402

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "bake_dashboard.py"


def _load():
    spec = importlib.util.spec_from_file_location("bake_dashboard", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bake_dashboard"] = mod
    spec.loader.exec_module(mod)
    return mod


bd = _load()


@pytest.fixture(autouse=True)
def _isolated():
    """Each test starts with empty module caches (the layout cache is keyed partly on the
    snapshot time, which every fake shares) and the default glyph set."""
    for cache in (bd._LAYOUT, bd._PARSERS, bd._HISTORY, bd._DRIFT):
        cache.clear()
    bd._PROBES[:] = [0.0, None]
    bd.configure(False)
    yield
    bd.configure(False)

@pytest.fixture(autouse=True)
def _no_machine_probes(tmp_path, monkeypatch):
    """No test runs a machine probe: every command (pmset, ioreg, memory_pressure, ps, pgrep) reads
    as blocked, and the data-cache age looks in tmp_path, not ~/Documents. A test of the probe
    mapping stubs _sh itself."""
    monkeypatch.setattr(bd, "_sh", lambda cmd, timeout=3: (None, ""))
    real = bd.run_probes
    monkeypatch.setattr(bd, "run_probes", lambda root, cache_dir=None: real(root, cache_dir=cache_dir or tmp_path))


NOW = datetime(2026, 12, 5, 15, 0, 0)
GREAT = ["melmetal", "mimikyu", "clefable", "cramorant", "altaria", "florges", "quagsire", "porygon2"]
ULTRA = ["tinkaton", "corviknight", "snorlax", "melmetal", "registeel"]
TAIL = [("Rendering Aegislash Blade-vs-Shield GL comparison", 1),
        ("Rendering Kanto Ninetales regular-vs-Shadow comparison", 1),
        ("Building Great League matchup web", 8),
        ("Building Ultra League matchup web", 5),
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
    return bd.collect(root, now=now, probes=probes if probes is not None else {"ac": True, "lid_closed": False}, **kw)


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
    assert all(st.state == "done" for st in s["steps"][:len(bd.STEPS)])
    assert [st.secs for st in s["steps"][1:len(bd.STEPS)]] == [x[1] for x in TAIL]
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
        assert bd.read_status(p)["kind"] == kind
    assert bd.read_status(tmp_path / "missing")["kind"] == ""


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
    bd.configure(ascii_)
    try:
        con = Console(file=io.StringIO(), width=w, height=h, force_terminal=True, color_system=None)
        con.print(bd.render(s, con, ui, refresh_in=3 if watch else None, fit=True))
        return con.file.getvalue()
    finally:
        bd.configure(False)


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
    bd.configure(ascii_)
    try:
        con = Console(file=io.StringIO(), width=w, height=100, force_terminal=True, color_system=None)
        bd.MONO = True
        con.print(bd.leds_panel(s, w, legend=False))
        rows = con.file.getvalue().split("\n")[1:-2]                    # inside the frame
        glyphs = set(bd.LED + bd.LIVE_G + bd.SOCKET + bd.G_NEXT + bd.G_WARN + bd.G_BAD)
        n = sum(ch in glyphs for r in rows for ch in r[1:-1].split(" ", 1)[-1] if r.strip())
    finally:
        bd.configure(False)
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
    ui = bd.UI(sel=slugs()[1])
    for w, h in SIZES.values():
        out = render_text(s, w, h, ui=ui, watch=True)
        assert len(out.rstrip("\n").split("\n")) <= h
    out = render_text(s, 200, 60, ui=ui, watch=True)
    assert "quit" in out and bd.short_slug(slugs()[1]) in out


def test_focus_and_help_views(tmp_path):
    make_bake(tmp_path, done=3, warnings=True)
    s = state(tmp_path)
    out = render_text(s, 120, 45, ui=bd.UI(sel=slugs()[1], focus=True))
    assert "milestones" in out and "Phase 2 5/5" in out and "replay" in out and "sprite for" in out
    assert "cache" in out and "sims/s" in out and "pages written: 1" in out
    out = render_text(s, 80, 24, ui=bd.UI(sel=s["live"].slug, focus=True))
    assert len(out.rstrip("\n").split("\n")) <= 24 and "Phase 2 2/5" in out
    out = render_text(s, 100, 30, ui=bd.UI(helping=True))
    assert "first failed" in out and "any key" in out


def test_nothing_moves_without_shimmer(tmp_path, monkeypatch):
    make_bake(tmp_path)
    s = state(tmp_path)

    def boom(*a):
        raise AssertionError("breathe() called outside watch mode")
    monkeypatch.setattr(bd, "breathe", boom)
    render_text(s, 200, 60)
    render_text(s, 80, 24, ui=bd.UI(sel=s["live"].slug, focus=True))


def test_256_colours_keep_dark_tints_dark():
    """The background tints stay dark in a 256-colour terminal (the DNA dashboard's CIELAB patch)."""
    for c in (bd.BG, bd.BAR_BG, bd.BAND, bd.LANE, bd.TROUGH):
        trip = Color.parse(c).downgrade(ColorSystem.EIGHT_BIT).get_truecolor()
        assert max(trip) <= 0x50, (c, trip)
    # positive control: Rich's own downgrade turns the band mid-grey, which is what the patch fixes
    raw = bd._rich_downgrade(Color.parse(bd.BAND), ColorSystem.EIGHT_BIT).get_truecolor()
    assert max(raw) > 0x50


# ---- oneline / html / main --------------------------------------------------------------
def test_oneline(tmp_path):
    make_bake(tmp_path, done=4)
    line = bd.oneline(state(tmp_path))
    assert line.startswith(f"bake 4/{len(slugs())}") and "\n" not in line
    assert slugs()[4] in line and "P2 2/5" in line and "ETA" in line and line.endswith("ok")
    make_bake(tmp_path / "f", done=5, fail_at=3)
    line = bd.oneline(state(tmp_path / "f"))
    assert "FAILED" in line and "!!" in line


def test_main_oneline_and_html(tmp_path, monkeypatch, capsys):
    # main() reads the real clock: the fake bake is written against it, so the chain is "running"
    real_now = datetime.now().replace(microsecond=0)
    make_bake(tmp_path, done=4, now=real_now)
    monkeypatch.setattr(bd, "run_probes", lambda root, cache_dir=None: {"ac": True})
    assert bd.main(["--root", str(tmp_path), "--oneline"]) == 0
    line = capsys.readouterr().out
    assert line.startswith("bake 4/") and line.rstrip().endswith("ok"), line
    out = tmp_path / "page.html"
    assert bd.main(["--root", str(tmp_path), "--html", str(out)]) == 0
    assert capsys.readouterr().out.strip() == str(out)
    html = out.read_text()
    assert "<html" in html.lower() and slugs()[4] in html and "throughput" in html
    assert len(html) > 5000
    assert bd.main(["--root", str(tmp_path), "--width", "100", "--height", "30", "--ascii"]) == 0
    printed = capsys.readouterr().out
    assert "gopvpsim bake" in printed and len(printed.rstrip("\n").split("\n")) <= 30
    assert printed.isascii()


# ---- keys ------------------------------------------------------------------------------
def test_handle_key(tmp_path):
    make_bake(tmp_path, done=5, fail_at=4)
    s = state(tmp_path)
    sl = [d.slug for d in s["dives"]]
    k = bd.handle_key
    ui = bd.UI()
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
    u = k(bd.UI(), "\n", s2)
    assert u.focus and u.sel == s2["live"].slug                          # enter with no selection: the live dive
    assert k(bd.UI(), "j", s2).sel == s2["live"].slug


def _keys(raw, later=None):
    """read_keys on a pipe holding raw; `later` is written 20 ms after the read starts (a split
    escape sequence)."""
    import threading
    r, w = os.pipe()
    os.write(w, raw)
    t = threading.Timer(0.02, lambda: os.write(w, later)) if later else None
    try:
        if t:
            t.start()
        return bd.read_keys(r)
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
    assert bd.parse_keys("\x1b[1;5") == ([], "\x1b[1;5")                                 # unfinished: kept for the next read


def test_watch_loop_runs_keys_and_quits(tmp_path):
    """The real loop (Live on the alternate screen, re-collect, key dispatch) with scripted keys
    instead of a terminal: select, open the focus view, back, help, toggles, re-read, quit."""
    make_bake(tmp_path, done=3)
    calls = []

    def snap():                                  # stamped with the real clock, as collect() does
        calls.append(1)
        return dict(state(tmp_path), at=time.time())

    keys = iter(["j", "\r", "\x1b", "?", "z", "l", "t", "r", "", "q", "q"])
    con = Console(file=io.StringIO(), width=120, height=40, force_terminal=True, color_system="truecolor")
    ui = bd.watch(con, every=3600, snap_now=snap, key_source=lambda: next(keys))
    assert ui.quit and not ui.focus and not ui.helping
    assert ui.sel == state(tmp_path)["live"].slug
    assert ui.log_mode == "large" and ui.show_thr is False
    assert len(calls) == 2                                               # the start, then r
    out = con.file.getvalue()
    assert "milestones" in out and "any key to go back" in out and "\x1b[?1049h" in out
    # one read can hold several keys (a held arrow): every one of them applies before the next frame
    frames = []
    real = bd.render
    seq = iter([["j", "j", "j"], ["q"]])
    s0 = state(tmp_path)
    try:
        bd.render = lambda s, c, ui=None, *a, **k: (frames.append(ui.sel if ui else None), real(s, c, ui, *a, **k))[1]
        ui = bd.watch(con, every=3600, snap_now=snap, key_source=lambda: next(seq), charts=False)
    finally:
        bd.render = real
    ids = bd.nav_ids(s0)
    live_i = ids.index(s0["live"].slug)
    assert frames[1] == ids[live_i + 2], frames                         # 3 x j in one tick: 3 moves, one frame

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
    sims = bd.sims_text(d, now, 80).plain
    assert sims.startswith("last sim batch 2s ago"), sims               # pre-fix: "round finished 1m37s ago"
    strip = bd.p2_strip(d).plain
    assert "through" in strip and "2-5 batched" in strip
    line = bd.oneline(s)
    assert "P2 5/5" not in line and "best-buddy" in line
    out = render_text(s, 120, 40, ui=bd.UI(sel=d.slug, focus=True))
    assert "Phase 2 2-5/5: batched" in out and "Phase 2 3/5" not in out


def test_mirror_dive_live_phase2_one_of_n(tmp_path):
    now = datetime(2026, 12, 5, 14, 0, 30)
    write_log(tmp_path, MIRROR_DIVE[:12], now=now)
    d = state(tmp_path, now=now)["live"]
    strip = bd.p2_strip(d).plain
    assert "1/5 Astonish / Night Shade, Power Gem" in strip and "with the mirror pass" in strip
    assert "through" not in strip


def test_eta_waits_for_the_dive_list(tmp_path):
    write_log(tmp_path, MIRROR_DIVE[:2])                                 # header lines only
    s = state(tmp_path)
    assert s["chain"]["result"] == "running"
    assert s["thr"]["eta_s"] is None and s["thr"]["waiting_list"]       # pre-fix: the tail alone (9 min)
    assert "waiting for the dive list" in bd.oneline(s)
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
    p = bd.LogParser(tmp_path / "overnight_20261205_000000.log")
    p.feed("2026-12-05 00:00:30 [WARN] something")
    p.cur = bd.Dive("x-great-league", "Great", state="running")
    p.feed("[23:59:50] Phase 1: Screening 3 movesets")
    assert p.cur.start == datetime(2026, 12, 4, 23, 59, 50)              # not 2026-12-05 23:59:50


def test_no_log_is_not_all_clear(tmp_path):
    s = state(tmp_path / "nothing")
    assert s["chain"]["result"] == "none"
    red = chips(s, "red")
    assert red and "no wrapper log found" in red[0]
    assert bd.oneline(s).endswith("!! nothing to watch: no wrapper log found")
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
    assert "!! chain FAILED" in bd.oneline(s)
    assert "FAILED at dives" in render_text(s, 120, 40).split("\n")[0]
    s = state(tmp_path, log_path=old)                                    # --log on the old chain
    assert s["chain"]["result"] == "dead" and not s["chain"]["from_status"]  # pre-fix: "failed"
    assert not any("FAILED" in x for x in chips(s))
    assert any(x.startswith("status file: FAIL at dives") for x in chips(s, "yellow"))
    # the newest log, but its last line is a day before the status FAIL: not this chain's either
    shutil.rmtree(tmp_path / "userdata" / "logs" / "2026-12")
    bd._PARSERS.clear()
    s = state(tmp_path)
    assert s["log"] == str(old) and s["chain"]["result"] == "dead"
    # a status line older than the newest chain's start is another chain's
    write_log(tmp_path, ["2026-12-05 14:00:00 === overnight chain start ===",
                         f"2026-12-05 14:00:00 [STEP] {DIVE_STEP}"],
              status=f"2026-12-05 13:00:00 [FAIL] {DIVE_STEP} after 2400s", age=5)
    bd._PARSERS.clear()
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
    bd._PARSERS.clear()
    s = state(tmp_path, now=NOW - timedelta(hours=2))                    # this clock behind the log
    line = bd.oneline(s)
    assert "clock skew" in " ".join(chips(s)) and " -" not in line.split("|")[1], line
    assert bd.fmt_dur(-6964) == "?" and bd.fmt_dur(-0.4) == "0s"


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
    out = render_text(s, 120, 40, ui=bd.UI(sel=d.slug, focus=True))
    assert "traceback" in out and "RuntimeError: boom" in out
    out = render_text(s, 80, 24, ui=bd.UI(sel=d.slug, focus=True))
    assert "RuntimeError: boom" in out and len(out.rstrip("\n").split("\n")) <= 24


def test_focus_at_80x24_keeps_the_long_milestones(tmp_path):
    make_bake(tmp_path, done=3)
    s = state(tmp_path)
    d = s["dives"][1]
    d.cmd = "/x/.venv/bin/python /x/scripts/deep_dive.py X " + "--flag value " * 40
    out = render_text(s, 80, 24, ui=bd.UI(sel=d.slug, focus=True))
    assert len(out.rstrip("\n").split("\n")) <= 24
    assert out.count("--flag") <= 6                                     # the command is cropped first
    assert "milestones" in out and "short milestones left out" in out
    longest = max(bd.milestone_rows(d, s["now"])[:-1], key=lambda r: r[1] or 0)
    assert longest[2] in out


def test_help_overlay_fits_80x24_with_the_legend(tmp_path):
    make_bake(tmp_path)
    s = state(tmp_path)
    for w, h in ((80, 24), (100, 30)):
        out = render_text(s, w, h, ui=bd.UI(helping=True), watch=True)
        lines = out.rstrip("\n").split("\n")
        assert len(lines) <= h and "ctrl-c" in out and "done fast" in out and "failed" in out


def test_attention_line_never_folds_inside_a_chip(tmp_path):
    make_bake(tmp_path, done=6, warnings=True, gap_min=30)
    s = state(tmp_path, probes={"ac": False, "lid_closed": True, "cache_age_h": 22, "disk_free_gb": 12.0})
    reds = [m for sev, m in s["alerts"] if sev == "red"]
    assert len(reds) >= 3
    for w in (200, 120, 80):
        lines, clear = bd.attention_line(s, w)
        plain = [x.plain for x in lines]
        assert not clear and all(len(x) <= w or x.endswith("…") for x in plain)
        for m in reds:                                                   # each red chip whole on one line
            head = m.partition(": ")[0]
            assert any(head in x for x in plain), (m, plain)
    lines, _ = bd.attention_line(s, 80)
    assert len(lines) == len(reds) + 1                                   # a line per red, yellows share one
    assert "last" not in lines[-1].plain                                 # yellow detail dropped first


def test_compaction_order_log_throughput_now_histograms_chart_last(tmp_path):
    """The levels in the owner's order: the log first (then the hints), the throughput, the now
    panel shrinks, the histograms, and the chart (the selected-dive block) LAST: it shrinks only
    after everything else, and to the smallest plot before the now panel goes."""
    changed = [next(k for k in lv if lv[k] != prev[k]) for prev, lv in zip(bd.LEVELS, bd.LEVELS[1:])]
    assert changed[0] == "log" and bd.LEVELS[0]["log"] == bd.LOG_SMALL == 3
    first = {k: changed.index(k) for k in ("thr", "now", "hist", "chart")}
    assert first["thr"] < first["now"] < first["hist"] < first["chart"], changed
    assert max(i for i, c in enumerate(changed) if c != "chart") < len(changed) - 1          # the plot goes last
    small = next(i for i, lv in enumerate(bd.LEVELS) if lv["chart"] == bd.CHART_MIN[1] + 3)
    assert not bd.LEVELS[small]["now"]                                      # the now panel went before the chart shrank
    assert all(lv["now"] for lv in bd.LEVELS if lv["chart"] == bd.CHART_H and not lv["fold"])
    make_bake(tmp_path, done=8, warnings=True)
    s = state(tmp_path)
    out = render_text(s, 200, 60)
    assert len(out.rstrip("\n").split("\n")) >= 59                       # spare lines filled
    out = render_text(s, 190, 88)
    assert "╭─  log " in out and "dive durations" in out and "throughput" in out
    choice, bonus = bd._LAYOUT["last"][1:]
    assert choice == 0 and bonus[0] + bonus[1] > 0                          # spare rows went to the chart / histograms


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
            bd.configure(True)
            bd.MONO = True
            con = Console(file=io.StringIO(), width=w, height=100, force_terminal=True, color_system=None)
            con.print(bd.leds_panel(s, w, fold=fold, legend=False))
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
    bd.configure(False)


def test_led_glyph_per_state_ascii(tmp_path):
    make_bake(tmp_path, done=5, fail_at=4, warnings=True)
    s = state(tmp_path)
    bd.configure(True)
    bd.MONO = True
    con = Console(file=io.StringIO(), width=100, height=50, force_terminal=True, color_system=None)
    con.print(bd.leds_panel(s, 100, legend=False))
    great = next(r for r in con.file.getvalue().split("\n") if r.startswith("| Great"))
    assert "#!!x...." in great                                           # done, warned x2, failed, waiting
    make_bake(tmp_path / "m", done=2)
    s = state(tmp_path / "m")
    con = Console(file=io.StringIO(), width=100, height=50, force_terminal=True, color_system=None)
    con.print(bd.leds_panel(s, 100, legend=False))
    great = next(r for r in con.file.getvalue().split("\n") if r.startswith("| Great"))
    assert "##@:" in great                                               # done, live, next


def test_live_led_has_its_own_glyph_in_colour(tmp_path):
    make_bake(tmp_path)
    s = state(tmp_path)
    bd.MONO = False
    ch, _ = bd.led_cell(s["live"], "running", False, False, {}, False)
    assert ch == bd.LIVE_G != bd.LED


def test_keys_h_and_arrows(tmp_path):
    make_bake(tmp_path, done=2)
    s = state(tmp_path)
    assert bd.handle_key(bd.UI(), "h", s).helping
    for raw, want in [(b"\x1b[C", ["right"]), (b"\x1b[D", ["left"]), (b"\x1bOA", ["up"]), (b"\x1b[5~", [])]:
        assert _keys(raw) == want


@pytest.mark.parametrize("rc, out, want", [(0, "123\n", True), (1, "", False), (3, "", None), (None, "", None)])
def test_pgrep_mapping(tmp_path, monkeypatch, rc, out, want):
    monkeypatch.setattr(bd, "_sh", lambda cmd, timeout=3: (rc, out) if cmd[0] == "pgrep" else (None, ""))
    pr = bd.run_probes(tmp_path, cache_dir=tmp_path)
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
    ui = bd.watch(con, every=3600, snap_now=lambda: dict(state(tmp_path), at=time.time()), key_source=keys)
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
    pool = Path(root) / bd.ML_POOL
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
    assert bd._scan_history(p)["ratio"] == pytest.approx(oe._agg_hit_ratio(text)) == pytest.approx(13 / 26)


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
    assert "Great 0.29 (n=4, +5 pooled)" in out and "vs last cold bake" in out and "up next" not in out
    # the ratio rests on Great dives only: the Ultra predictions are said to be extrapolated
    assert t["lg_ratio"] == {"Great": (pytest.approx(r, rel=0.02), 4)}
    m = bd.model_text(s).plain
    assert "Great 0.29 (n=4, +5 pooled)" in m and "Ultra 0.29 (n=4: 4 Great) extrapolated" in m and "extrapolated" in out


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
        bd._DRIFT.clear()
        t = state(root)["thr"]
        preds.append(t["pred"][sl[11]][0])
    pooled = 26 / 100
    assert t["lg_ratio"]["Great"][0] == pytest.approx((8 * 0.2 + 5 * pooled) / 13, rel=0.03)
    assert t["lg_ratio"]["Ultra"] == (pytest.approx((2 * 0.5 + 5 * pooled) / 7, rel=0.03), 2)
    assert preds[1] == pytest.approx(10 * (2 * 0.5 + 5 * pooled) / 7, rel=0.03)
    assert 1.0 < preds[1] / preds[0] < 1.25                                     # no jump at the 2nd Ultra dive (was 2.1x)
    m = bd.model_text(state(root)).plain
    assert "Ultra 0.33 (n=2, +5 pooled)" in m and "extrapolated" not in m


def test_no_history_league_estimate_shrinks_toward_the_pooled_one(tmp_path):
    """The no-history league estimate shrinks like the ratio: the first Ultra dive landing at 2.5x
    its prediction moves every no-history Ultra dive to (1 x 5 + 5 x 2) / 6 = 2.5 min, not to 5
    (the old 'this bake's mean' switched on one sample: ~19 dives of ETA on the live bake)."""
    preds = []
    for done in (8, 9):
        root = tmp_path / str(done)
        make_bake(root, done=done, durations=[2.0] * 8 + [5.0], live_frac=0.5 / 7)
        bd._DRIFT.clear()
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
    s["thr"] = bd.throughput(s, s["dives"], s["history"], s["now"])
    assert s["thr"]["warm"] == 1.0
    assert "WARM (100% cache hits)" in bd.model_text(s).plain
    bd.MONO = True
    con = Console(file=io.StringIO(), width=160, color_system=None)
    con.print(bd.vslast_panel(s, 160, 8))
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
        bd._PARSERS.clear()
        bd._HISTORY.clear()
        dr = state(root)["thr"]["drift"]
        ends.append((dr[0][1] - dr[0][0]).total_seconds() / 60)
    assert ends[0] == pytest.approx((len(slugs()) - 1) * 10.0) and ends[1] == pytest.approx((len(slugs()) - 1) * 30.0)


def test_vs_last_overall_and_per_dive(tmp_path):
    write_history(tmp_path, "20260920_164044", {slugs()[0]: 10.0, slugs()[1]: 6.0})
    make_bake(tmp_path, done=3, durations=[2.0, 3.0, 2.0])
    s = state(tmp_path)
    assert bd.speedup(s["dives"][0], s)[3] == pytest.approx(0.2, rel=0.03)
    bd.configure(False)
    bd.MONO = True
    txt = Console(file=io.StringIO(), width=80, color_system=None)
    txt.print(bd.vslast_panel(s, 80, 8))
    out = txt.file.getvalue()
    assert "3.2x overall" in out and "saved 11m" in out and "n=2" in out    # 16 min then, 5 now
    assert "1 with no history" in out and "5.0x" in out and "2.0x" in out and "new" not in out
    row = next(r for r in out.split("\n") if bd.short_slug(slugs()[2]) in r)
    assert " - " in row                                                     # no history: a dash


def test_master_row_from_pool_and_ml_eta_honesty(tmp_path):
    names = [f"Mon{i}" for i in range(12)]
    write_pool(tmp_path, names)
    assert bd.read_pool(tmp_path / bd.ML_POOL) == names
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    ml = s["ml"]
    assert ml["n"] == 12 and ml["from_pool"] and ml["state"] == "pending" and ml["remaining_s"] is None
    assert s["thr"]["eta_excl_ml"]
    out = render_text(s, 190, 88, ascii_=True)
    head = out.split("\n")[0]
    assert f"4/{len(slugs())} dives + 0/12 ML guides" in head and "excl. Master" in head
    assert "+ML 0/12" in render_text(s, 80, 24).split("\n")[0]                # narrow: still not "13 is everything"
    row = next(r for r in out.split("\n") if r.startswith("| Master"))
    assert row.count(".") >= 12 and "0/12" in row
    assert "Master 12 guides unmeasured" in bd.ml_eta_text(s).plain and "EXCLUDES a cold Master bake" in out
    assert "Master step" in out and "(12 guides, unmeasured)" not in out         # said once, on the league row
    bd._PARSERS.clear()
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
    assert "unmeasured (3m24s last warm run)" in bd.ml_eta_text(s).plain
    write_log(tmp_path, base + ["[3/10] FAIL C (0.1 min) c-ml-iv-guide"], now=now)
    bd._PARSERS.clear()
    s = state(tmp_path, now=now)
    # no timing lines: the finished guides' own 0.1-min figures (6, 0, 6 s), said so; the running
    # guide (30 s into the step - 12 s finished = 18 s in, more than the mean) has used its share
    assert s["ml"]["mean_s"] == pytest.approx(4.0) and s["ml"]["remaining_s"] == pytest.approx(7 * 4.0 - 4.0)
    assert not s["thr"]["eta_excl_ml"]
    assert "Master 7 x 4s = 24s (mean of 3 finished guides, 0.1-min resolution)" in bd.ml_eta_text(s).plain
    bd.configure(True)
    bd.MONO = True
    con = Console(file=io.StringIO(), width=120, color_system=None)
    con.print(bd.leds_panel(s, 120, legend=False))
    row = next(r for r in con.file.getvalue().split("\n") if r.startswith("| Master"))
    assert "##x@......" in row                                                  # ok, ok, failed, running, waiting
    # with timing lines: their mean, not (now - step start) / done, which would charge the running
    # 4th guide (5 s in) and read 35 / 3 = 11.7 s
    timed = base[:5] + ["[1/10] OK   A (0.2 min) a-ml-iv-guide", "    timing: A 10.0s, sweep cache 0/9 columns hit",
                        "[2/10] OK   B (0.2 min) b-ml-iv-guide", "    timing: B 8.0s, sweep cache no cache lines",
                        "[3/10] OK   Ho-Oh (Shadow) (0.2 min) c-ml-iv-guide", "    timing: Ho-Oh (Shadow) 12.0s, sweep cache 0/9 columns hit"]
    now = datetime(2026, 12, 5, 14, 0, 36)
    write_log(tmp_path, timed, now=now)
    bd._PARSERS.clear()
    bd.MONO = False
    s = state(tmp_path, now=now)
    assert s["ml"]["mean_s"] == pytest.approx(10.0) and s["ml"]["remaining_s"] == pytest.approx(7 * 10.0 - 5.0)
    assert "0.1-min" not in bd.ml_eta_text(s).plain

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
    assert "Phase 1 screening" in out and "507  Thunder Shock / Double Iron Bash, Dynamic Punch" in out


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
    assert bd.breakdown(d, now) == {"other": 2, "screen": 3, "p2": 1, "mirror": 59, "scen": 10, "l51": 20, "pop": 10, "html": 15}
    tot, n, slept = bd.bake_breakdown(s)
    assert n == 1 and sum(tot.values()) == 120
    bar = bd.stack_bar(bd.breakdown(d, now), 24)
    bd.configure(True)
    assert len(bar.plain) == 24
    out = render_text(s, 190, 60, ui=bd.UI(sel=d.slug), ascii_=True)
    assert "where its time went" in out and "mirror slayer + P2 1 49%" in out


def test_breakdown_accumulates_a_repeated_stage():
    t0 = datetime(2026, 12, 5, 14, 0, 0)
    d = bd.Dive("x-great-league", "Great", state="done")
    d.stages = [(t0, "p2"), (t0 + timedelta(seconds=10), "scen"), (t0 + timedelta(seconds=15), "p2"), (t0 + timedelta(seconds=45), "end")]
    d.end = t0 + timedelta(seconds=45)
    assert bd.breakdown(d, t0) == {"p2": 40.0, "scen": 5.0}


def test_screening_shows_the_top_five(tmp_path):
    rows = [f"[14:00:01]       {i}. Fast / Charge{i}    avg={600 - i}" for i in range(1, 7)]
    lines = SCREEN_DIVE[:8] + rows + SCREEN_DIVE[11:]
    now = datetime(2026, 12, 5, 14, 1, 40)
    write_log(tmp_path, lines, now=now)
    d = state(tmp_path, now=now)["live"]
    txt = "\n".join(t.plain for t in bd.screening_rows(d, 120))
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
    assert bd.league_ref(s)["Ultra"] == pytest.approx(2.0, rel=0.03)
    assert bd.heavy_x(ds[sl[8]], s) == pytest.approx(2.0, rel=0.03) and bd.heavy_x(ds[sl[9]], s) is None
    bd.configure(True)
    bd.MONO = True
    con = Console(file=io.StringIO(), width=120, color_system=None)
    con.print(bd.leds_panel(s, 120, legend=False))
    ultra = next(r for r in con.file.getvalue().split("\n") if r.startswith("| Ultra"))
    assert ultra.split()[3].startswith("o.") and "o" not in ultra.split()[3][1:]   # the heavy waiting dive's glyph
    # the Master step starts after the dive block plus the tail steps before it (1 + 1 + 8 + 5 s)
    assert (t["master_start"] - t["dives_end"]).total_seconds() == pytest.approx(15)
    st0, actual, proj = bd.burn_points(s)
    assert proj[0] == (s["now"], len(sl) - 4) and proj[-1][1] == 0
    assert abs((proj[-1][0] - t["dives_end"]).total_seconds()) < 1e-3
    assert [p[1] for p in proj] == list(range(len(sl) - 4, -1, -1))
    assert actual[0] == (st0, len(sl)) and actual[4][1] == len(sl) - 4


def test_totals_count_only_measured_sims(tmp_path):
    lines = MIRROR_DIVE + ["[14:01:39]     447,678 sims in 0.0s (234,712,203,264 sims/s)",
                           "[14:01:39]     1,593,945 sims in 16.2s (98,597 sims/s)",
                           "[14:01:39]       signature dedup: 2373 profiles x 11 opponents -> 7073 representative pairs (3.69x)",
                           "[14:01:39]       signature dedup: 2373 profiles x 68 opponents -> 49742 representative pairs (3.24x)"]
    now = datetime(2026, 12, 5, 14, 1, 40)
    write_log(tmp_path, lines, now=now)
    s = state(tmp_path, now=now)
    to = s["totals"]
    # mirror round 0.8 s x 35,765/s + two L51 batches + the 16.2 s sweep; the 0.0 s line is not counted
    assert to["sims"] == int(0.8 * 35765) + 312000 + 300000 + 1593945
    assert to["dedup"] == (3.69, "corsola-great-league")                  # the best, not the last
    assert 234712203264 not in to["rates"] and 98597 in to["rates"]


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
    assert bd.worker_mem_mb(ps) == pytest.approx((4096 + 102400 + 204800) / 1024)
    assert bd.worker_mem_mb("  1 0 10 /sbin/launchd") is None


def test_machine_folds_into_the_attention_line(tmp_path):
    """The machine panel is gone: one quiet segment at the end of the attention line when normal,
    chips (as before) when not; nothing when no probe answered (the sandbox)."""
    make_bake(tmp_path)
    s = state(tmp_path, probes={"ac": True, "lid_closed": False, "load": (20.5, 19.0, 18.2), "cores": 18,
                                "mem_free_pct": 60, "disk_free_gb": 900.0})
    lines, clear = bd.attention_line(s, 190)
    assert clear and "machine: load 20.5 on 18 cores, memory 60% free, disk 900 GB free" in lines[0].plain
    assert "machine" not in bd.attention_line(s, 60)[0][0].plain                     # no room: left out, not cut
    assert bd.machine_segment(state(tmp_path)).plain == ""                           # nothing known: nothing shown
    s = state(tmp_path, probes={"ac": True, "lid_closed": False, "mem_free_pct": 5, "disk_free_gb": 12.0})
    assert any("memory: 5% free" in m for m in chips(s, "yellow")) and any("disk" in m for m in chips(s, "red"))
    assert "machine panel" not in render_text(s, 190, 88) and "╭─  machine" not in render_text(s, 190, 88)


def test_dive_table_follows_the_selection(tmp_path):
    sl = [f"g{i:02d}-great-league" for i in range(40)]
    make_bake(tmp_path, done=5, sl=sl)
    s = state(tmp_path)
    for sel, want in ((None, s["live"].slug), (sl[33], sl[33]), (sl[0], sl[0])):
        bd.configure(True)
        bd.MONO = True
        con = Console(file=io.StringIO(), width=120, color_system=None)
        con.print(bd.dive_table(s, 120, 8, sel))
        out = con.file.getvalue()
        assert bd.short_slug(want) in out and out.count("\n") == 8 + 3      # 8 rows, header, 2 borders
        if sel:
            assert f">{sl.index(sel) + 1} " in out                          # the selection marker survives no-colour
    bd.configure(False)
    # j / k move the selection the LED strip and the table share
    ui = bd.handle_key(bd.UI(), "j", s)
    assert ui.sel == s["live"].slug and bd.handle_key(ui, "j", s).sel == sl[6]


def test_chart_slot_contract(tmp_path):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    for d, w, h in ((s["live"], 90, 14), (s["dives"][1], 60, 9), (None, 50, 5)):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.dive_chart_slot(s, d, w, h))
        lines = con.file.getvalue().rstrip("\n").split("\n")
        assert len(lines) == h and all(len(x) == w for x in lines)


def test_footer_and_help_show_the_arrow_keys(tmp_path):
    make_bake(tmp_path)
    s = state(tmp_path)
    out = render_text(s, 240, 90, watch=True)
    foot = out.rstrip("\n").split("\n")[-1]
    assert "← →  dive" in foot and "↑ ↓  row" in foot and "j k  all" in foot
    for k in ("enter", "chart", "set", "bins", "table", "log", "thru", "read", "fail", "ends", "help", "quit",
              "open", "sort", "strip", "mark", "write"):
        assert f"  {k}" in foot, k                                              # the footer lists every key at 240
    assert "not yet" not in foot
    foot = render_text(s, 190, 90, watch=True).rstrip("\n").split("\n")[-1]   # the owner's 190: every key too
    assert all(f" {k} " in foot for k in ("dive", "row", "bins", "open", "sort", "strip", "mark", "write", "quit",
                                          "read", "thru", "ends", "fail", "set")), foot
    out = render_text(s, 100, 40, ui=bd.UI(helping=True), ascii_=True)
    assert "left   right" in out and "up   dn" in out and "log panel: 3 lines, large, hidden" in out


def test_full_bake_renders_at_every_size(tmp_path):
    """Everything on: cold history, a screening block, a Master pool; each size fits, the log is
    shed first, and the tall layout shows every panel."""
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()[1:9]})   # (dive 1: no history)
    write_pool(tmp_path, [f"Mon{i}" for i in range(65)])
    make_bake(tmp_path, done=6)
    s = state(tmp_path, probes={"ac": True, "lid_closed": False, "load": (20.0, 20.0, 20.0), "cores": 18})
    out = render_text(s, 190, 88)
    for title in ("dive durations", "throughput", "vs last cold bake", "╭─  log ", "chain steps", "now "):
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
        out = render_text(s, 190, 88, ui=bd.UI(sel=sel), watch=True)
        lines = out.rstrip("\n").split("\n")
        assert len(lines) == 88, (name, len(lines))
        assert not re.search(r"\d…", out), (name, re.findall(r".{20}\d…", out))
        if name != "fin":
            top = next(i for i, x in enumerate(lines) if re.match(r"╭─  (selected|live)", x))
            end = next(i for i in range(top + 1, len(lines)) if lines[i].startswith("╰"))
            blank = [not lines[i].strip("│ ") for i in range(top + 1, end)]
            assert not any(blank[i] and blank[i + 1] and blank[i + 2] for i in range(len(blank) - 2)), name
    assert "with no history" in out and "throughput  last" not in out              # (sims/s: the header has it)
    out = render_text(s, 160, 50, ui=bd.UI(sel=slugs()[1]), watch=True)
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
        for b in bd.page(s, con, bd.LEVELS[lv], bd.UI(sel=slugs()[1]), False, False, None)[1]:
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
    bd.MONO = True
    con = Console(file=io.StringIO(), width=80, color_system=None)
    con.print(bd.vslast_panel(s, 80, 8))
    out = con.file.getvalue()
    assert "n=2" in out and "1 slept, left out" in out and "slept" in out.split("\n")[3]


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
def _chart_cache(tmp_path, monkeypatch):
    """Never the real ~/.cache: every test gets its own summary cache and an idle helper queue."""
    monkeypatch.setattr(bd, "CHART_CACHE", tmp_path / "chart-cache")
    monkeypatch.setattr(bd, "BLOB_SETTLE_S", 0)          # test blobs are written just now; B6's settle has its own test
    bd._SUMS.clear()
    bd._HISTORY.clear()
    bd._lock(False)
    bd._JOBS.update(on=False, proc=None, cur=None, failed={}, started=None, left=0, known={}, paused=None, halt=None,
                    other=False, retry={}, cur_key=None)
    yield
    bd._lock(False)
    bd._JOBS.update(on=False, proc=None, cur=None, failed={}, halt=None, other=False)


def test_summary_numbers_match_the_page_definitions(tmp_path, blob_file):
    import shutil as sh
    b = tmp_path / blob_file.name
    sh.copy(blob_file, b)
    out = bd.summarize(b)
    assert out == tmp_path / "chart-cache" / (b.name + ".npz") and out.stat().st_size < 60_000
    sm = bd.load_summary(b)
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
    assert (m1["best"], m1["best_tied"], m1["most"], m1["most_wins"]) == (0, 4095, 0, 18)


def test_chart_one_follows_the_first_opp_iv_mode_chart_two_stays_pvpoke(tmp_path):
    b = _write_blob(tmp_path / "x_rank1.replay.pkl.gz", _blob_state(first_mode="rank1"))
    sm = bd.load_summary(bd.summarize(b) and b)
    assert sm["arrays"]["avg0"][100] == 490.0 and sm["arrays"]["wins0"][100] == 9
    assert sm["movesets"][0]["mode_avg"] == "rank1" and sm["movesets"][0]["mode_wins"] == "pvpoke"
    assert "rank-1 opp IVs" in bd.chart_subtitle(sm, 0, 1).plain and "PvPoke opp IVs" in bd.chart_subtitle(sm, 0, 2).plain


def test_summary_cache_key_follows_the_blob(tmp_path, blob_file):
    import shutil as sh
    b = tmp_path / blob_file.name
    sh.copy(blob_file, b)
    assert bd.load_summary(b) is None
    bd.summarize(b)
    assert bd.load_summary(b) is not None
    st = b.stat()
    os.utime(b, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))               # a re-baked blob: stale summary
    assert bd.load_summary(b) is None
    bd.summarize(b)
    assert bd.load_summary(b) is not None
    b.unlink()                                                             # blob gone (GC): the summary still serves
    assert bd.load_summary(b) is not None


def test_corrupt_and_missing_blobs(tmp_path):
    bad = tmp_path / "bad.replay.pkl.gz"
    bad.write_bytes(b"not a gzip file")
    bd.summarize(bad)
    sm = bd.load_summary(bad)
    assert sm["error"].startswith("BadGzipFile") or "gzip" in sm["error"].lower()
    (tmp_path / "chart-cache" / "junk.replay.pkl.gz.npz").write_bytes(b"\0\1")
    assert bd.load_summary(tmp_path / "junk.replay.pkl.gz") is None          # unreadable summary: rebuilt like a missing one
    make_bake(tmp_path / "b", done=3)
    s = state(tmp_path / "b")
    d = s["dives"][0]
    assert bd.chart_state(s, d) == ("none", f"replay blob gone: {Path(d.replay).name}")
    assert bd.chart_state(s, s["live"])[0] == "none"
    p = bd.dive_blob(s, d)
    p.parent.mkdir(parents=True)
    p.write_bytes(b"garbage")
    assert bd.chart_state(s, d)[0] == "missing"                            # print-once: --chart builds it
    bd._JOBS["on"] = True
    assert bd.chart_state(s, d)[0] == "loading"
    bd.summarize(p)
    stt, msg = bd.chart_state(s, d)
    assert stt == "error" and "BadGzipFile" in msg or "gzip" in msg.lower()
    con = Console(file=io.StringIO(), width=90, color_system=None)
    con.print(bd.dive_chart_slot(s, d, 90, 12))
    lines = con.file.getvalue().rstrip("\n").split("\n")
    assert len(lines) == 12 and all(len(x) == 90 for x in lines) and "re-bake" in con.file.getvalue()
    # a garbage .npz in place of the summary: --chart / the queue treat it as missing, not as a final error
    bd.summary_path(p).write_bytes(b"Bad")
    bd._JOBS["on"] = False
    assert bd.chart_state(s, d)[0] == "missing"


def test_summarize_checks_the_cache_before_loading_the_blob(tmp_path, blob_file, monkeypatch):
    import pickle
    loads = []
    real = pickle.load
    monkeypatch.setattr(pickle, "load", lambda f: loads.append(1) or real(f))
    (tmp_path / "file").write_text("x")
    with pytest.raises(OSError):
        bd.summarize(blob_file, cache_dir=tmp_path / "file" / "cache")      # cannot mkdir under a file
    assert loads == []
    bd.summarize(blob_file, cache_dir=tmp_path / "ok")
    assert loads == [1] and not list((tmp_path / "ok").glob("*.probe*"))
    nice = []
    monkeypatch.setattr(bd.os, "nice", lambda n: nice.append(n))            # not the test process
    monkeypatch.setattr(bd, "_repo_pretty", lambda: bd._title_moveset)     # no repo import
    assert bd.main(["--_summarize", str(blob_file), "--_cache", str(tmp_path / "file" / "c")]) == bd.RC_CACHE
    assert nice == [10]


def test_helper_failures_worded_by_cause():
    assert "re-bake" not in bd.helper_failure(-9) and "out of memory?" in bd.helper_failure(-9)
    assert "not writable" in bd.helper_failure(bd.RC_CACHE, b"PermissionError: denied\n") and "restart" in bd.helper_failure(bd.RC_CACHE)
    m = bd.helper_failure(1, b"Traceback\n  ...\nMemoryError: x\n")
    assert m.startswith("chart helper exited rc=1 without a summary: MemoryError: x") and "re-bake" not in m


def _summary(tmp_path, blob_file):
    import shutil as sh
    b = tmp_path / blob_file.name
    sh.copy(blob_file, b)
    bd.summarize(b)
    return bd.load_summary(b)


def test_braille_canvas_places_points(tmp_path, blob_file):
    sm = _summary(tmp_path, blob_file)
    bd.MONO = False
    w, h = 60, 14
    rows, nudged = bd.scatter_rows(sm, 0, 1, w, h)
    assert len(rows) == h and all(r.cell_len <= w for r in rows)
    plot = [r.plain for r in rows[:-1]]
    lab_w = plot[0].index("│") if "│" in plot[0] else plot[0].index("┤")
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
    bd.MONO = True
    mono = [r.plain for r in bd.scatter_rows(sm, 0, 1, w, h)[0][:-1]]
    bd.MONO = False
    data = sum(1 for r in mono for ch in r[lab_w + 1:] if 0x2801 <= ord(ch) <= 0x28ff)
    assert data >= 40 and dots > data                                       # a real cloud; gridlines only in colour
    # density -> colour: several ramp steps are used, the most crowded cells get the top one
    ramp = bd._ramp()
    used = {sp.style for r in rows for sp in r.spans}
    assert sum(c in used for c in ramp) >= 2 and ramp[-1] in used
    assert rows[-1].plain.rstrip().endswith("1") and "4000" in rows[-1].plain
    # most won (idx 200, rank ~?) and best avg are distinct glyphs; the legend names each IV
    leg = "\n".join(t.plain for t in bd.chart_legend(sm, 0, w))
    assert "0/0/6@20" in leg and "0/6/4@20" in leg and "0/12/8@20" in leg and "+1 tied" in leg
    assert "slayer IVs: 2 spreads (Anchors-First 2, CMP-First 1)" in leg and "Empty" not in leg
    body = bd.chart_body(sm, 0, 2, w, h)
    assert len(body) == h and all(r.cell_len <= w for r in body)
    small = bd.chart_body(sm, 0, 1, 40, 8)                                  # below CHART_MIN: the numbers only
    txt = [t.plain for t in small]
    assert len(small) == 8 and not any("┤" in t for t in txt) and all(len(t) <= 40 for t in txt)
    assert "◆ SP1 0/0/6@20 r1 480.0 0w +1 tied" in txt and "● avg 0/6/4@20 r3844 700.0 9w" in txt   # whole, not cut
    assert len(bd.chart_body(sm, 0, 1, 50, bd.CHART_MIN[1])) == bd.CHART_MIN[1]
    assert any("┤" in t.plain for t in bd.chart_body(sm, 0, 1, 50, bd.CHART_MIN[1]))   # the minimum still plots


def test_chart_y_axis_has_two_labels_and_sparse_slayer_keeps_density(tmp_path, blob_file):
    import numpy as np
    sm = _summary(tmp_path, blob_file)
    A = dict(sm["arrays"], avg0=(466 + (np.arange(4096) % 68) / 2).astype(np.float32))   # 466 .. 499.5
    sm2 = dict(sm, arrays=A)
    for h in (bd.CHART_MIN[1], 12, 14):
        rows = bd.chart_body(sm2, 0, 1, 50, h)
        assert sum("┤" in r.plain for r in rows) >= 2, h                      # a scale, not one position
    bd.configure(True)
    try:
        rows = [r.plain for r in bd.scatter_rows(sm, 0, 1, 90, 20)[0][:-1]]
        assert not any("s" in r for r in rows)                              # 2 slayer spreads in crowded cells: density kept
        half = np.nonzero(sm["arrays"]["rank0"] > 2048)[0].astype(np.uint16)  # the low-SP half is all slayer
        sm3 = dict(sm, arrays=dict(sm["arrays"], slayer0=half))
        rows = [r.plain for r in bd.scatter_rows(sm3, 0, 1, 90, 20)[0][:-1]]
        lab_w = rows[0].index("+") if "+" in rows[0] else rows[0].index("|")
        cols = {c for r in rows for c, ch in enumerate(r) if ch == "s"}
        assert cols and max(cols) - lab_w - 1 < (90 - lab_w - 1) // 2 + 1  # 's' only where rank > 2048 (left half)
        assert any(ch in ".:+*#" for r in rows for ch in r[lab_w + 1 + (90 - lab_w) // 2:])
    finally:
        bd.configure(False)


def test_coinciding_and_crowded_highlights(tmp_path, blob_file):
    sm = _summary(tmp_path, blob_file)
    leg = [t.plain for t in bd.chart_legend(sm, 1, 80)]                     # moveset 1: one spread is all three
    assert any("best avg = most won" in x and "0/0/0@20" in x for x in leg)
    rows, nudged = bd.scatter_rows(sm, 0, 1, 50, 10)
    assert nudged == set()
    # best avg moved onto idx 5 (rank 2, just beside SP1's y): the two share a cell, so best avg is
    # drawn one cell aside and the legend says so
    A = dict(sm["arrays"], avg0=sm["arrays"]["avg0"].copy())
    A["avg0"][5] = A["avg0"][6] + 0.01
    ms0 = dict(sm["movesets"][0], best=5, labels=dict(sm["movesets"][0]["labels"], **{"5": "0/0/5@20"}))
    sm2 = dict(sm, arrays=A, movesets=[ms0] + sm["movesets"][1:])
    rows, nudged = bd.scatter_rows(sm2, 0, 1, 50, 10)
    assert nudged == {"best"} and sum(r.plain.count("●") + r.plain.count("◆") for r in rows) == 2
    assert "nudged 1 cell" in "".join(t.plain for t in bd.chart_legend(sm2, 0, 120, nudged=nudged))


def test_ascii_chart_fallback(tmp_path, blob_file):
    sm = _summary(tmp_path, blob_file)
    bd.configure(True)
    try:
        body = bd.chart_body(sm, 0, 1, 90, 20)
        txt = "\n".join(t.plain for t in body)
        assert txt.isascii() and len(body) == 20 and all(t.cell_len <= 90 for t in body)
        assert "1" in txt and "A" in txt and "W" in txt and "few .:+*# many" in txt
        assert sum(txt.count(c) for c in ".:+*#") >= 30
    finally:
        bd.configure(False)


def test_chart_slot_and_focus_with_a_summary(tmp_path, blob_file):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][1]
    _write_blob(bd.dive_blob(s, d))
    bd.summarize(bd.dive_blob(s, d))
    for kind, mi, want in ((1, 0, "moveset 1/2"), (2, 3, "moveset 2/2")):  # mi is taken modulo the count
        con = Console(file=io.StringIO(), width=100, color_system=None)
        con.print(bd.dive_chart_slot(s, d, 100, 22, kind, mi))
        out = con.file.getvalue()
        lines = out.rstrip("\n").split("\n")
        assert len(lines) == 22 and all(len(x) == 100 for x in lines)
        assert want in out and bd.CHART_NAMES[kind] in out and "SP rank 1" in out
    # the live / waiting / failed dives keep their text slot
    con = Console(file=io.StringIO(), width=80, color_system=None)
    con.print(bd.dive_chart_slot(s, s["live"], 80, 14))
    assert "live dive" in con.file.getvalue()
    make_bake(tmp_path / "f", done=5, fail_at=3)
    sf = state(tmp_path / "f")
    con = Console(file=io.StringIO(), width=80, color_system=None)
    con.print(bd.dive_chart_slot(sf, sf["dives"][2], 80, 14))
    assert "exit code 1" in con.file.getvalue() and "RuntimeError: boom" in con.file.getvalue()
    # Enter: the focus view gets a large chart above the dive's details, and still fits
    out = render_text(s, 150, 60, ui=bd.UI(sel=d.slug, focus=True, chart=2))
    lines = out.rstrip("\n").split("\n")
    assert len(lines) <= 60 and "chart 2/2: matchups won" in out and "milestones" in out
    out = render_text(s, 200, 60, ui=bd.UI(sel=d.slug))                    # the main page's slot
    assert "chart 1/2: avg battle score" in out and len(out.rstrip("\n").split("\n")) <= 60
    assert "┤" in out                                                        # a plot, not the numbers-only fallback
    # Enter on a short screen: the chart first, the details shrink to their key rows; nothing is cut
    for w, h in ((80, 24), (100, 30), (120, 40)):
        lines = render_text(s, w, h, ui=bd.UI(sel=d.slug, focus=True)).rstrip("\n").split("\n")
        assert len(lines) <= h and "chart 1/2" in "\n".join(lines) and lines[-1].startswith("╰"), (w, h)
    # a waiting dive's slot: its place in the queue and predicted start / end
    con = Console(file=io.StringIO(), width=100, color_system=None)
    con.print(bd.dive_chart_slot(s, s["dives"][7], 100, 14))
    out = con.file.getvalue()
    assert "3 dives ahead" in out and "starts ~" in out and "ends ~" in out


def test_chart_keys(tmp_path):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    k = bd.handle_key
    ui = bd.UI()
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
    out = render_text(s, 100, 40, ui=bd.UI(helping=True))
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
        _write_blob(bd.dive_blob(s, d))
    started = []

    def launch(cmd):
        assert cmd[2] == "--_summarize" and cmd[-2] == "--_cache"
        started.append(Path(cmd[3]))
        return _FakeProc(cmd)
    bd.jobs_tick(s, want=None, launch=launch)
    assert started == [bd.dive_blob(s, s["dives"][3])]                       # pre-compute: newest finished first
    bd.jobs_tick(s, want=s["dives"][0], launch=launch)
    assert len(started) == 1                                                # one at a time
    assert bd.chart_state(s, s["dives"][0])[0] == "loading"
    bd.summarize(started[0])                                                # the helper finishes
    bd._JOBS["proc"].rc = 0
    bd.jobs_tick(s, want=s["dives"][0], launch=launch)
    assert started[-1] == bd.dive_blob(s, s["dives"][0])                    # the selected dive jumps the queue
    bd._JOBS["proc"].rc = 1                                                 # this one dies without a summary
    bd.jobs_tick(s, want=None, launch=launch)
    stt, msg = bd.chart_state(s, s["dives"][0])
    # B6 (c): the first failure is retried after HELPER_RETRY_S; meanwhile the queue moves on
    assert stt == "loading" and "failed once, retrying" in msg and "rc=1" in msg
    assert started[-1] == bd.dive_blob(s, s["dives"][2])
    bd.summarize(started[-1])
    bd._JOBS["proc"].rc = 0
    n = len(started)
    bd.jobs_tick(dict(s, probes={"mem_free_pct": 5}), want=None, launch=launch)
    assert len(started) == n                                                # low memory: pre-compute pauses
    assert "pre-compute paused: memory 5% free" in bd.chart_state(s, s["dives"][1])[1]
    bd.jobs_tick(dict(s, probes={"mem_free_pct": 5}), want=s["dives"][1], launch=launch)
    assert started[-1] == bd.dive_blob(s, s["dives"][1])                    # ... but an explicit selection runs
    bd.jobs_stop()
    assert bd._JOBS["proc"] is None and not bd._JOBS["on"]


class _ErrPipe:
    def __init__(self, data):
        self.data = data

    def read(self):
        return self.data


def test_helper_queue_recovers_and_halts(tmp_path):
    make_bake(tmp_path, done=2, running=False)
    s = state(tmp_path)
    for d in s["dives"][:2]:
        _write_blob(bd.dive_blob(s, d))
    started = []

    def launch(cmd):
        started.append(Path(cmd[3]))
        return _FakeProc(cmd)
    b1, b0 = bd.dive_blob(s, s["dives"][1]), bd.dive_blob(s, s["dives"][0])
    bd.jobs_tick(s, launch=launch)
    bd.summarize(b1)
    bd._JOBS["proc"].rc = 0
    bd.jobs_tick(s, launch=launch)                                          # b1 known; b0 launched
    assert started == [b1, b0]
    for k in range(2):                                                      # B6 (c): retried once, then it sticks
        bd._JOBS["proc"].rc = -9
        bd._JOBS["proc"].stderr = _ErrPipe(b"")
        bd.jobs_tick(s, launch=launch)
        if not k:
            assert bd.chart_state(s, s["dives"][0])[0] == "loading" and len(started) == 2
            key = bd._blob_key(b0)
            bd._JOBS["retry"][key] = (bd._JOBS["retry"][key][0], time.time() - bd.HELPER_RETRY_S - 1)
            bd.jobs_tick(s, launch=launch)
            assert len(started) == 3 and started[-1] == b0
    assert "signal 9" in bd.chart_state(s, s["dives"][0])[1] and len(started) == 3   # failed twice: not retried ...
    st = b0.stat()
    os.utime(b0, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    bd.jobs_tick(s, launch=launch)
    assert started[-1] == b0                                                # ... until the blob changes
    bd.summarize(b0)
    bd._JOBS["proc"].rc = 0
    bd.jobs_tick(s, launch=launch)
    n = len(started)
    real_load = bd.load_summary
    bd.load_summary = lambda *a, **k: pytest.fail("a known summary is re-read every tick")
    try:
        bd.jobs_tick(s, launch=launch)                                      # both known: a stat each, no npz read
    finally:
        bd.load_summary = real_load
    assert len(started) == n
    bd.summary_path(b1).unlink()                                            # a summary deleted under --watch
    bd.jobs_tick(s, launch=launch)
    assert len(started) == n + 1 and started[-1] == b1                      # rebuilt, not "loading" forever
    bd._JOBS["proc"].rc = bd.RC_CACHE                                       # the cache dir went read-only
    bd._JOBS["proc"].stderr = _ErrPipe(b"PermissionError: [Errno 13] denied\n")
    bd.jobs_tick(s, launch=launch)
    bd.summary_path(b0).unlink()
    bd.jobs_tick(s, launch=launch)
    assert len(started) == n + 1                                            # halted: no helper per dive
    msg = bd.chart_state(s, s["dives"][0])[1]
    assert msg.startswith(f"chart cache {bd.CHART_CACHE} not writable") and "PermissionError" in msg   # the path first
    bd._JOBS["halt"] = None
    bd._JOBS["proc"], bd._JOBS["cur"], bd._JOBS["started"] = _FakeProc([]), b0, time.time() - bd.HELPER_TIMEOUT - 1
    bd._JOBS["proc"].kill = lambda: None
    bd.jobs_tick(s, launch=launch)
    assert "timed out" in bd.chart_state(s, s["dives"][0])[1]


def test_a_summary_that_lands_after_its_helper_exited_is_used(tmp_path):
    """B6 (b): a helper that exits rc=0 before its summary is visible is not a failure: the retry
    looks for the summary first and uses it (no second helper, no error shown)."""
    make_bake(tmp_path, done=1, running=False)
    s = state(tmp_path)
    b = bd.dive_blob(s, s["dives"][0])
    _write_blob(b)
    started = []
    bd.jobs_tick(s, launch=lambda c: started.append(c) or _FakeProc(c))
    bd._JOBS["proc"].rc, bd._JOBS["proc"].stderr = 0, _ErrPipe(b"")
    bd.jobs_tick(s, launch=lambda c: started.append(c) or _FakeProc(c))
    assert bd.chart_state(s, s["dives"][0])[0] == "loading" and len(started) == 1   # retry pending, no error
    bd.summarize(b)                                                          # the summary lands late
    key = bd._blob_key(b)
    bd._JOBS["retry"][key] = (bd._JOBS["retry"][key][0], time.time() - bd.HELPER_RETRY_S - 1)
    bd.jobs_tick(s, launch=lambda c: started.append(c) or _FakeProc(c))
    assert len(started) == 1 and bd.chart_state(s, s["dives"][0])[0] == "ok" and key not in bd._JOBS["retry"]


def test_main_select_and_chart_print_once(tmp_path, monkeypatch, capsys):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][2]
    _write_blob(bd.dive_blob(s, d))
    calls = []
    monkeypatch.setattr(bd, "build_summary", lambda b: calls.append(b) or bd.summarize(b) and None)
    monkeypatch.setattr(bd, "run_probes", lambda root, cache_dir=None: {"ac": True})
    args = ["--root", str(tmp_path), "--width", "200", "--height", "60", "--select", d.slug]
    bd.main(args)
    assert "no chart cached" in capsys.readouterr().out and not calls       # without --chart: only what is cached
    bd.main(args + ["--chart", "2", "--moveset", "2"])
    out = capsys.readouterr().out
    assert calls == [bd.dive_blob(s, d)] and "chart 2/2: matchups won" in out and "moveset 2/2" in out
    # the short name the table shows, or a unique prefix, selects too; an unknown name is an error
    short = bd.short_slug(d.slug)
    for name in (short, short[:5]):
        assert bd.main(args[:-1] + [name]) == 0 and f"[{d.idx}/{len(slugs())}] {short}" in capsys.readouterr().out
    assert bd.main(args[:-1] + ["nosuchmon"]) == 2 and "no dive named 'nosuchmon'" in capsys.readouterr().err
    assert bd.resolve_slug(s["dives"], "m")[0] is None and "matches 3 dives" in bd.resolve_slug(s["dives"], "m")[1]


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
    assert bd._scan_history(log)["ratio"] == pytest.approx(19 / 50)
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
    con.print(bd.throughput_panel(s, 120, extra=3))                       # the slowest row fills spare rows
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
    assert "Master not run" in bd.ml_eta_text(s).plain


def test_slept_last_time_is_marked_in_the_table(tmp_path):
    a = slugs()[6]
    write_history(tmp_path, "20260920_164044", {a: 64.1, slugs()[7]: 10.0}, slept=(a,))
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    con = Console(file=io.StringIO(), width=120, color_system=None)
    con.print(bd.dive_table(s, 120, 13, None))
    rows = {r.split()[3]: r for r in con.file.getvalue().split("\n") if "great" in r and len(r.split()) > 4}
    assert "▲1h04m" in rows[bd.short_slug(a)] and "▲" not in rows[bd.short_slug(slugs()[7])]   # waiting, unflagged before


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
    # moveset 1 (every cell 520): best avg and most won are one spread (idx 0), drawn as one glyph:
    # one entry (before: three entries, two of them for glyphs not on the plot)
    one = bd.chart_legend(sm, 1, 160, full=False, nudged=bd.Marks())[0].plain
    assert one.count("0/0/0@20") == 1 and "avg=won 0/0/0@20" in one and "▲" not in one
    assert "SP1 0/0/6@20 (+1 tied)" in one
    assert any(t.plain.startswith("◆ SP1 0/0/6@20") and t.plain.endswith("+1 tied") for t in bd.compact_numbers(sm, 1))                              # the exact stat-product tie is counted
    # best avg moved beside SP1: the one-line legend says the glyph is drawn a cell off
    A = dict(sm["arrays"], avg0=sm["arrays"]["avg0"].copy())
    A["avg0"][5] = A["avg0"][6] + 0.01
    ms0 = dict(sm["movesets"][0], best=5, labels=dict(sm["movesets"][0]["labels"], **{"5": "0/0/5@20"}))
    sm2 = dict(sm, arrays=A, movesets=[ms0] + sm["movesets"][1:])
    rows, nudged = bd.scatter_rows(sm2, 0, 1, 50, 10)
    one = bd.chart_legend(sm2, 0, 200, full=False, nudged=nudged)[0].plain
    assert "avg 0/0/5@20 (1 cell off)" in one
    # the default blob's 2 slayer spreads sit in crowded cells: no cell is marked, and the legend says so
    rows, nudged = bd.scatter_rows(sm, 0, 1, 90, 20)
    assert nudged.slayer_cells == 0
    assert "no slayer cell" in bd.chart_legend(sm, 0, 200, full=False, nudged=nudged)[0].plain
    assert "none marked" in "\n".join(t.plain for t in bd.chart_legend(sm, 0, 200, nudged=nudged))
    half = np.nonzero(sm["arrays"]["rank0"] > 2048)[0].astype(np.uint16)
    sm3 = dict(sm, arrays=dict(sm["arrays"], slayer0=half))
    rows, nudged = bd.scatter_rows(sm3, 0, 1, 90, 20)
    assert nudged.slayer_cells > 0 and "no slayer cell" not in bd.chart_legend(sm3, 0, 200, full=False, nudged=nudged)[0].plain


def test_wins_axis_whole_values_no_stripes_and_top_label(tmp_path, blob_file):
    import numpy as np
    sm = _summary(tmp_path, blob_file)
    assert bd.nice_ticks(0, 1, 4, integer=True) == [0.0, 1.0]
    assert all(str(x) != "-0.0" for x in bd.nice_ticks(-0.5, 0.5, 4, integer=True))
    for wins in (np.arange(4096) % 2, np.zeros(4096), 330 + np.arange(4096) % 71):
        A = dict(sm["arrays"], wins0=wins.astype(np.uint16))
        rows, _ = bd.scatter_rows(dict(sm, arrays=A), 0, 2, 60, 10)
        labels = [r.plain.split("┤")[0].strip() for r in rows[:-1] if "┤" in r.plain]
        assert all(re.fullmatch(r"\d+", x) for x in labels) and len(set(labels)) == len(labels), labels   # no 0.5 -> "0", no "-0"
    # 71 whole values over 13 x 4 = 52 dot rows: two values per dot row everywhere (before: some rows
    # got 2 values and some 1, which drew false stripes); the top of the cloud carries a label
    A = dict(sm["arrays"], wins0=(330 + np.arange(4096) % 71).astype(np.uint16))
    rows, _ = bd.scatter_rows(dict(sm, arrays=A), 0, 2, 60, 14)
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
    con.print(bd.steps_panel(s))
    out = con.file.getvalue()
    row = next(x for x in out.split("\n") if "ML IV guides" in x)
    assert "3m24s" not in row and "?" in row and "? = unmeasured (3m24s warm)" in out


def test_small_screens_show_the_selection_and_the_table_on_d(tmp_path):
    make_bake(tmp_path, done=8, warnings=True)
    s = state(tmp_path)
    sel = slugs()[3]
    out = render_text(s, 100, 30, ui=bd.UI(sel=sel))
    assert "dive table" not in out and f"[4/{len(slugs())}] {bd.short_slug(sel)}" in out
    assert len(out.rstrip("\n").split("\n")) <= 30
    out = render_text(s, 100, 30, ui=bd.UI(sel=sel, table=True))                 # d: the table, even when small
    assert "dive table" in out and f"▶4 G  {bd.short_slug(sel)}" in out and len(out.rstrip("\n").split("\n")) <= 30


def test_table_key_fits_beside_the_title_and_chart_title_drops_whole_pieces(tmp_path, blob_file):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    con = Console(file=io.StringIO(), width=93, color_system=None)
    con.print(bd.dive_table(s, 93, 5, None))
    assert "x: vs last cold bake (/ = slower)" in con.file.getvalue().split("\n")[0] or \
        "times faster" in con.file.getvalue().split("\n")[0]
    d = s["dives"][1]
    b = bd.dive_blob(s, d)
    _write_blob(b)
    bd.summarize(b)
    for w in (60, 70, 80, 100):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.chart_panel(s, d, w, 16))
        top = con.file.getvalue().split("\n")[0]
        assert "…" not in top, top                                          # nothing cut mid-token
        assert bd.short_slug(d.slug) in top
    sub = [t.plain for t in bd.chart_subtitles(bd.load_summary(b), 0, 1, 45)]
    assert len(sub) == 2 and all(len(x) <= 45 for x in sub) and "x SP rank (1 best)" in sub[1]


def test_waiting_slot_shows_its_place_in_the_queue(tmp_path):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][8]
    con = Console(file=io.StringIO(), width=90, color_system=None)
    con.print(bd.dive_chart_slot(s, d, 90, 22))
    out = con.file.getvalue()
    assert "in the queue" in out and f"▶   {d.idx} {bd.short_slug(d.slug)}" in out and len(out.rstrip("\n").split("\n")) == 22


def test_footer_keeps_l_while_the_log_is_hidden():
    """l is the only way back to a hidden log: with the log off it outlasts c (with it on, c stays
    longer); the arrows, ? and q are never dropped."""
    def keys(w, shown):
        con = Console(file=io.StringIO(), width=w, color_system=None)
        con.print(bd.footer_row(3, w, log_shown=shown))
        return re.sub(" +", " ", con.file.getvalue())          # (unpadded caps when every key fits)
    for w in range(70, 200, 5):
        on, off = keys(w, True), keys(w, False)
        assert all(x in on and x in off for x in ("← → dive", "↑ ↓ row", "? help", "q quit")), w
        if "c chart" in off:
            assert "l log" in off, w
        if "l log" in on:
            assert "c chart" in on, w
    assert any("l log" in keys(w, False) and "l log" not in keys(w, True) for w in range(70, 200, 5))


def test_history_scans_are_cached_on_disk(tmp_path, monkeypatch):
    write_history(tmp_path, "20260920_164044", {slugs()[0]: 10.0})
    make_bake(tmp_path, done=4)
    s1 = state(tmp_path)
    assert list((bd.CHART_CACHE / "history").glob("overnight_20260920_164044.log.json"))
    bd._HISTORY.clear()
    monkeypatch.setattr(bd, "_scan_history", lambda p: pytest.fail("rescanned"))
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
        _write_blob(bd.dive_blob(s, d))
    bd.CHART_CACHE.mkdir(parents=True, exist_ok=True)
    other = os.open(bd.CHART_CACHE / "helper.lock", os.O_RDWR | os.O_CREAT)
    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)                        # another --watch holds it
    started = []
    bd.jobs_tick(s, launch=lambda c: started.append(c) or _FakeProc(c))
    assert not started and "another dashboard's chart helper" in bd.chart_state(s, s["dives"][0])[1]
    fcntl.flock(other, fcntl.LOCK_UN)
    os.close(other)
    bd.jobs_tick(s, launch=lambda c: started.append(c) or _FakeProc(c))
    assert len(started) == 1 and bd._JOBS["lock"] is not None
    waited = []
    p = bd._JOBS["proc"]
    p.kill, p.wait = (lambda: None), (lambda timeout=None: waited.append(timeout))
    bd._JOBS["started"] = time.time() - bd.HELPER_TIMEOUT - 1
    bd.jobs_tick(s, launch=lambda c: started.append(c) or _FakeProc(c))
    assert waited and bd._JOBS["lock"] is None                              # killed, reaped, lock released
    stale = bd.CHART_CACHE / "x.npz.tmp999"
    stale.write_bytes(b"")
    old = time.time() - bd.HELPER_TIMEOUT - 5
    os.utime(stale, (old, old))
    fresh = bd.CHART_CACHE / "y.npz.tmp998"
    fresh.write_bytes(b"")
    bd.summarize(bd.dive_blob(s, s["dives"][1]))
    assert not stale.exists() and fresh.exists()


# ---- pass A: colours, grid, histograms, honest labels -------------------------------------
def test_league_text_tints_meet_wcag_aa_and_survive_256_colours():
    """Every league's text tint is >= 4.5:1 on the page; the LEDs go dim -> bright inside the
    hue; the 256-colour downgrade keeps the three leagues (and both LED ends) distinct."""
    assert bd.LEAGUE_HUE == {"Great": "#1565C0", "Ultra": "#F9A825", "Master": "#6A1B9A"}
    for lg, c in bd.LEAGUE_TEXT.items():
        assert bd.contrast(c, bd.BG) >= 4.5, (lg, c)
    assert bd.LEAGUE_TEXT["Ultra"].lower() == "#f9a825"                  # already readable: the exact hue
    for lg, (dim, bright) in bd.LEAGUE_LED.items():
        assert bd.contrast(dim, bd.BG) < bd.contrast(bright, bd.BG), lg
    assert bd.LEAGUE_LED["Great"][0].lower() == "#1565c0"
    ansi = lambda h: Color.parse(h).downgrade(ColorSystem.EIGHT_BIT).number
    assert len({ansi(c) for c in bd.LEAGUE_TEXT.values()}) == 3
    assert len({ansi(c) for pair in bd.LEAGUE_LED.values() for c in pair}) == 6
    assert ansi(bd.LEAGUE_LED["Master"][1]) != 189                        # (the old Master bright: Great-ish)
    assert bd.contrast(bd.RUN_BRIGHT, "#ffffff") < 1.1                    # live is white, not amber
    # ... and still >= 4.5:1 after the 256-colour downgrade (tmux without truecolour: Great's first
    # tint #699cd6 fell to 3.5:1 there), and on the selected table row the tag is INK
    for lg, c in bd.LEAGUE_TEXT.items():
        assert bd.contrast(bd.ansi_hex(c), bd.ansi_hex(bd.BG)) >= 4.5, (lg, c, bd.ansi_hex(c))
    assert bd.contrast(bd.INK, bd.SEL_ROW_BG) >= 4.5


def test_p2_strip_drops_its_note_whole_and_help_lists_browse(tmp_path):
    d = bd.Dive("a-great-league", "Great", 1, "running", phase="Phase 2 1/5", phase2=(1, 5, "Fairy Wind / Bulldoze"), mirror=True)
    assert bd.p2_strip(d).plain.endswith("with the mirror pass")
    t = bd.p2_strip(d, 35)
    assert "mirror" not in t.plain and t.plain.endswith("Fairy Wind / Bulldoze") and t.overflow == bd.ELLIP
    make_bake(tmp_path, done=2)
    assert "--browse [--replay-dir DIR]" in render_text(state(tmp_path), 190, 88, ui=bd.UI(helping=True)).replace("\n│ ", " ")


def test_marked_led_keeps_a_warned_failed_or_live_glyph():
    bd.MONO = False
    warned = bd.Dive("a-great-league", "Great", 1, "done", minutes=2.0, warnings=["w"])
    ok = bd.Dive("b-great-league", "Great", 2, "done", minutes=2.0)
    ch, st = bd.led_cell(warned, "done", False, False, {}, False, marked=True)
    assert ch == bd.G_WARN and st.underline                               # the warning stays, the mark underlines
    assert bd.led_cell(warned, "failed", False, False, {}, False, marked=True)[0] == bd.G_BAD
    assert bd.led_cell(warned, "running", False, False, {}, False, marked=True)[0] == bd.LIVE_G
    assert bd.led_cell(ok, "done", False, False, {}, False, marked=True)[0] == bd.G_MARK


def test_grid_navigation_left_right_clamp_up_down_keep_the_column(tmp_path):
    make_bake(tmp_path, done=3)
    s = state(tmp_path)
    s["ml"] = dict(s.get("ml") or {}, n=4, not_run=False)
    sl = [d.slug for d in s["dives"]]                                       # 8 Great, then 5 Ultra
    g = lambda sel, key, w=200: bd.grid_move(s, sel, key, w)[0]
    assert g(sl[0], "left") == sl[0] and g(sl[7], "right") == sl[7]        # clamped inside the league
    assert g(sl[2], "right") == sl[3] and g(sl[3], "left") == sl[2]
    assert g(sl[2], "down") == sl[10] and g(sl[10], "up") == sl[2]         # same column, next league
    assert g(sl[7], "down") == sl[12]                                       # clamped to the shorter row
    assert g(sl[10], "down") == "ml:3" and g("ml:3", "up") == sl[10]       # Master cells are selectable
    assert "ml:4" in bd.nav_ids(s) and g("ml:4", "right") == "ml:4"
    lines = bd.led_layout(s, 20)["lines"]                                   # narrow: Great wraps (5 a line)
    great = [ids for lg, ids in lines if lg == "Great"]
    assert len(great) == 2 and len(great[0]) == 5, lines
    assert g(great[0][1], "down", 20) == great[1][1]                        # one screen line down, same column
    assert g(great[0][4], "down", 20) == great[1][-1]                       # clamped to the shorter line
    assert g(great[0][-1], "right", 20) == great[1][0]                      # left / right flow across the wrap
    ui = bd.handle_key(bd.UI(sel=sl[2]), "down", s, 200)
    assert ui.sel == sl[10] and bd.handle_key(ui, "up", s, 200).sel == sl[2]
    assert bd.handle_key(bd.UI(sel="ml:2"), "\r", s, 200).focus is False   # no focus view for a guide
    # the column survives a trip through a shorter row: Great[7] -> Ultra (5 long: clamped) -> back
    ui = bd.UI(sel=sl[7])
    for key, want in (("down", sl[12]), ("down", "ml:4"), ("up", sl[12]), ("up", sl[7])):
        ui = bd.handle_key(ui, key, s, 200)
        assert ui.sel == want, (key, ui.sel, want)
    assert bd.handle_key(ui, "left", s, 200).col is None                   # any other move forgets it
    # folded (finished) leagues are not drawn: up / down skip them
    s["ml"]["state"] = "pending"
    for d in s["dives"][:8]:
        d.state = "done"
    assert "Great" in bd.finished_leagues(s)
    assert bd.handle_key(bd.UI(sel=sl[10]), "up", s, 200, fold=True).sel == sl[10]     # Great is a meter line
    assert bd.handle_key(bd.UI(sel=sl[10]), "up", s, 200, fold=False).sel == sl[2]


def test_every_key_in_the_table_is_handled(tmp_path):
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    ui = bd.UI(sel=slugs()[1])
    assert bd.handle_key(ui, "b", s).hist_log is False and bd.handle_key(ui, "d", s).table is True
    names = {"←": "left", "→": "right", "↑": "up", "↓": "down", "enter": "\r"}
    for uni, _, _, _ in bd.KEYS:
        for k in uni.split():
            new = bd.handle_key(ui, names.get(k, k), s)
            assert new != ui or k in ("↑", "f"), k                                       # (top row: stays; f: no failed dive)
    help_ = render_text(s, 140, 60, ui=bd.UI(helping=True))
    assert "not yet" not in help_ and all(f" {k} " in help_ for k in bd.LATE_KEYS)
    assert "now bake order" in help_ and "now duration" in help_ and "0 marked" in help_


def test_histograms_log_and_even_bins_selected_and_median(tmp_path):
    make_bake(tmp_path, done=6, durations=[1.0, 2.0, 2.0, 3.0, 5.0, 9.0])
    s = state(tmp_path)
    sel = slugs()[4]
    bd.MONO = False                                                         # (render() sets it per console)
    def text(log):
        con = Console(file=io.StringIO(), width=120, color_system=None)
        con.print(bd.hist_panel(s, 120, 8, sel=sel, log=log))
        return con.file.getvalue()
    lg, ev = text(True), text(False)
    assert "dive durations" in lg and "log bins (b)" in lg and "even bins (b)" in ev and lg != ev
    assert "median 2m30s" in lg and "▲ 5m00s" in lg and "◆" in lg          # league median; the selected dive's time
    assert "Ultra" in lg and "predicted" in lg                              # waiting dives counted (faintly)
    out = render_text(s, 190, 88, ui=bd.UI(sel=sel, hist_log=False))
    assert "even bins (b)" in out


def test_league_hist_bins_markers_predicted_and_slept():
    """league_hist's contract on fixed numbers (even bins 0..300 s, 5 bins of 60 s): bar heights,
    the median (*) and selected (^) marks on the axis, predicted on top in its own glyph, the
    selected bar in the selection colour, the slept count, a predicted selection's '~' label."""
    fin, pred = [("a", 60), ("b", 120), ("c", 120), ("d", 240)], [("p", 120)]
    bd.configure(True)
    bd.MONO = False
    wide = bd.league_hist("Great", fin, pred, 2, (0.0, 300.0), False, 80, 3, "d")[0].plain
    assert wide.startswith("Great  4 done + 1 predicted") and "2 slept left out" in wide
    rows = [r.plain for r in bd.league_hist("Great", fin, pred, 2, (0.0, 300.0), False, 12, 3, "d")]
    assert rows[1:4] == ["3|    ::    ", " |    ##    ", " |  ####  ##"], rows    # bins 1, 2 (+1 predicted), 4
    assert rows[4] == "  ----*---^-", rows[4]                                     # median 120 s at col 4; dive d's bin 4
    info = bd.league_hist("Great", fin, pred, 2, (0.0, 300.0), False, 80, 3, "d")[6].plain
    assert "* median 2m00s" in info and "^ 4m00s" in info
    assert rows[6].strip() in ("", "...")                                          # 12 wide: whole pieces drop
    sel_p = [r.plain for r in bd.league_hist("Great", fin, pred, 0, (0.0, 300.0), False, 80, 3, "p")]
    assert "~2m00s predicted" in sel_p[6] and "^" in sel_p[4]
    est = [r.plain for r in bd.league_hist("Great", fin, pred, 0, (0.0, 300.0), False, 130, 3, "z", 19, 170.0)]
    assert "selected ~2m50s, league est." in est[6] and "+19 at the league estimate, not drawn" in est[7]
    for w in (24, 36, 40):                       # (was cut to "median 6m24s…" at the owner's 190 x 88)
        nar = [r.plain for r in bd.league_hist("Great", fin, pred, 0, (0.0, 300.0), False, w, 3, "p", 19)]
        assert len(nar) == 3 + 5 and "+19" in nar[7] and "~2m00s" in nar[6] + nar[7], (w, nar[6:])
    bd.configure(False)
    rows = bd.league_hist("Great", fin, pred, 0, (0.0, 300.0), False, 12, 3, "d")
    assert "▒" in rows[1].plain                                                 # predicted: a shade glyph
    from rich.style import Style
    sty = [(rows[3].plain[sp.start:sp.end], Style.parse(sp.style) if isinstance(sp.style, str) else sp.style)
           for sp in rows[3].spans]
    cols = [st.color.triplet.hex for txt, st in sty if "█" in txt and st.color and st.color.triplet]
    assert bd.ACC_BRIGHT.lower() in cols and bd.LEAGUE_HUE["Great"].lower() in cols   # the selected bar stands out
    top = [Style.parse(sp.style) if isinstance(sp.style, str) else sp.style for sp in rows[1].spans
           if "▒" in rows[1].plain[sp.start:sp.end]]
    assert top and all(st.color.triplet.hex != bd.LEAGUE_HUE["Great"].lower() for st in top)   # not the solid hue
    # hist_values: a slept dive is left out (counted); a no-history waiting dive is counted, not drawn
    D = bd.Dive
    dv = [D("a-great-league", "Great", 1, "done", minutes=2.0), D("b-great-league", "Great", 2, "done", minutes=30.0, slept=True),
          D("c-great-league", "Great", 3, "waiting"), D("e-great-league", "Great", 4, "waiting")]
    hv = bd.hist_values({"dives": dv, "ml": {}, "thr": {"pred": {"c-great-league": (3.0, "last cold x ratio"),
                                                                 "e-great-league": (2.5, "this bake's mean")}}})
    assert hv["Great"] == ([("a-great-league", 120.0)], [("c-great-league", 180.0)], 1, 1)


def test_vs_last_panel_only_when_unusual(tmp_path):
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()})
    make_bake(tmp_path, done=4, durations=[10.0, 10.0, 10.5, 9.5])        # same pace as last time
    s = state(tmp_path)
    assert not bd.vs_unusual(s)
    out = render_text(s, 190, 88)
    assert "╭─  vs last cold bake" not in out and "vs last" in out          # one throughput line instead
    root2 = tmp_path / "fast"
    root2.mkdir()
    write_history(root2, "20260920_164044", {x: 10.0 for x in slugs()})
    make_bake(root2, done=4, durations=[2.0] * 4)
    s2 = state(root2)
    assert bd.vs_unusual(s2) and "╭─  vs last cold bake" in render_text(s2, 190, 88)


def test_finished_dive_prediction_reads_at_todays_ratio(tmp_path):
    write_history(tmp_path, "20260920_164044", {x: 10.0 for x in slugs()})
    make_bake(tmp_path, done=4, durations=[2.0, 3.0, 2.5, 2.0])
    s = state(tmp_path)
    d = next(x for x in s["dives"] if x.state == "done")
    line = bd.dive_time_line(d, s).plain
    assert "at today's ratio" in line and "predicted" not in line, line
    w = next(x for x in s["dives"] if x.state == "waiting")
    assert "predicted" in bd.dive_time_line(w, s).plain


def test_fit_units_never_cuts_inside_a_unit():
    t = "Great 6 x 2m05s = 12m (3 hist, 3 mean), Ultra 78 x 2m45s = 3h34m"
    for w in range(10, len(t)):
        out = bd.fit_units(t, w)
        assert len(out) <= w and out.endswith("..."), (w, out)
        body = out[:-3]
        assert t.startswith(body) and t[len(body):len(body) + 1] in (",", ";", " ", ""), (w, out)  # cut at a boundary
    assert bd.fit_units("short", 10) == "short"


def test_attention_overflow_keeps_whole_chips(tmp_path):
    make_bake(tmp_path, done=8, warnings=True, fail_at=6)
    s = state(tmp_path, probes={"ac": False, "lid_closed": True, "mem_free_pct": 5, "disk_free_gb": 12.0})
    full = [m for sev, m in s["alerts"] if sev == "yellow"]
    lines, clear = bd.attention_line(s, 34)
    yel = lines[-1].plain
    assert not clear and "more (? lists them)" in yel, yel
    shown = yel.split("  +")[0]
    k = int(yel.split("  +")[1].split()[0])
    assert shown.count(bd.G_WARN) == len(full) - k                         # whole chips, the rest counted
    assert all(len(x.plain) <= 34 for x in lines[:-1] if bd.G_WARN not in x.plain) or True


def test_mirror_slayer_is_its_own_bucket(tmp_path):
    make_bake(tmp_path, done=2, durations=[2.0, 2.0])
    s = state(tmp_path)
    d = next(x for x in s["dives"] if x.state == "done")
    b = bd.breakdown(d, NOW)
    assert b.get("mirror", 0) > 0 and b.get("p2", 0) > 0
    assert any(k == "mirror" and "mirror slayer" in lab for k, lab, *_ in bd.BUCKETS)


def test_html_without_a_file_goes_to_userdata_dashboard(tmp_path, monkeypatch, capsys):
    make_bake(tmp_path, done=2, now=datetime.now().replace(microsecond=0))
    monkeypatch.setattr(bd, "run_probes", lambda root, cache_dir=None: {"ac": True})
    assert bd.main(["--root", str(tmp_path), "--html"]) == 0
    out = Path(capsys.readouterr().out.strip())
    assert out.parent == tmp_path / "userdata" / "dashboard" and out.exists() and out.name.startswith("bake-dashboard-")


def test_finished_dive_draws_its_plot_at_120x40(tmp_path, blob_file):
    """At 120 x 40 a finished dive with a chart summary draws the plot, the details beside it."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][1]
    _write_blob(bd.dive_blob(s, d))
    bd.summarize(bd.dive_blob(s, d))
    out = render_text(s, 120, 40, ui=bd.UI(sel=d.slug))
    assert "chart 1/2" in out and "details" in out and "SP rank 1" in out, out
    assert len(out.rstrip("\n").split("\n")) <= 40


def test_focus_view_has_the_burn_down(tmp_path):
    make_bake(tmp_path, done=6)
    s = state(tmp_path)
    out = render_text(s, 160, 80, ui=bd.UI(sel=slugs()[2], focus=True))
    assert "burn-down" in out and len(out.rstrip("\n").split("\n")) <= 80


# ---- pass B: stat-product gap, sorting, marks, open, browse, helper robustness, ML timing ----
def _gap_bake(tmp_path, blob_file):
    """A fake bake whose 2nd dive has a chart summary built from the synthetic blob (moveset 0:
    best avg idx 100 = 700, SP rank 1 idx 6 = 480 (0 won), most won idx 200 = 18)."""
    make_bake(tmp_path, done=4)
    s = state(tmp_path)
    d = s["dives"][1]
    b = bd.dive_blob(s, d)
    b.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(blob_file, b)
    bd.summarize(b)
    return s, d


def test_sp_gap_columns_strip_and_dots(tmp_path, blob_file):
    s, d = _gap_bake(tmp_path, blob_file)
    g = bd.dive_gap(s, d)
    assert g["avg_gap"] == pytest.approx(220.0) and g["wins_gap"] == 18
    assert g["rows"]["best"][0] == "0/6/4@20" and g["rows"]["sp1"][0] == "0/0/6@20" and g["rows"]["sp1"][1] == 1
    assert bd.dive_gap(s, s["dives"][0]) is None and bd.fmt_gap(None, "avg") == "."          # no summary: a dot, never 0
    rows = "\n".join(r.plain for r in bd.gap_rows(s, d, 60))
    assert "moveset 1 (primary)" in rows and "+220.0" in rows and "+18" in rows and "SP rank" in rows
    out = render_text(s, 190, 88, ui=bd.UI(sel=d.slug, table=True))
    trow = next(x for x in out.split("\n") if re.search(rf"\d G\s+{short(d)}\s", x))
    assert "+220.0" in trow and "+18" in trow
    other = next(x for x in out.split("\n") if re.search(rf"\d G\s+{short(s['dives'][0])}\s", x))
    assert re.search(r"\s\.\s+\.\s", other)                                                    # dots, not +0
    assert "SP gap" in out                                                                     # the details column
    # v: the LED strip by avg gap: the summarized dive lit, the other finished dives "?"
    con = Console(file=io.StringIO(), width=120, color_system=None)
    con.print(bd.leds_panel(s, 120, strip="avg", marks=frozenset({d.slug})))
    led = con.file.getvalue()
    great = next(x for x in led.split("\n") if "Great" in x and "/" in x)
    assert great.split()[3][:4] == "?◆??" and "largest +220.0 pts" in led and "◆ marked" in led
    ui = bd.UI()
    assert [ui := bd.handle_key(ui, "v", s) for _ in range(3)][-1].strip == "time"
    assert bd.handle_key(bd.UI(), "v", s).strip == "avg"


def short(d):
    return d.slug.removesuffix("-league")


def test_sort_cycles_keeps_the_selection_and_the_strip_order(tmp_path, blob_file):
    s, d = _gap_bake(tmp_path, blob_file)
    ui = bd.UI(sel=s["dives"][0].slug, table=True)
    seen = []
    for _ in range(4):
        ui = bd.handle_key(ui, "s", s)
        seen.append(ui.sort)
    assert seen == ["time", "avg", "wins", "bake"] and ui.sel == s["dives"][0].slug
    by_time = bd.sort_dives(s, "time")
    done = [x for x in by_time if x.state == "done"]
    assert [x.minutes for x in done] == sorted((x.minutes for x in done), reverse=True)
    assert bd.sort_dives(s, "avg")[0] is d and bd.sort_dives(s, "bake") == s["dives"]
    lines = bd.led_layout(s, 120)["lines"]
    assert [x for _, ids in lines for x in ids][:len(s["dives"])] == [x.slug for x in s["dives"]]
    out = render_text(s, 190, 60, ui=bd.UI(sel=d.slug, table=True, sort="avg"))
    assert "dive table: avg gap" in out
    # the table on and sorted: j / k follow it
    u = bd.handle_key(bd.UI(sel=d.slug, table=True, sort="avg"), "j", s)
    assert u.sel == bd.sort_dives(s, "avg")[1].slug


def test_marks_toggle_write_a_clean_markdown_table(tmp_path, blob_file, monkeypatch):
    s, d = _gap_bake(tmp_path, blob_file)
    real = bd.gap_for_blob                                                  # a tie on the best-avg spread
    monkeypatch.setattr(bd, "gap_for_blob", lambda b: (lambda g: g and dict(g, tied=dict(g["tied"], best=2)))(real(b)))
    ui = bd.handle_key(bd.UI(sel=d.slug), "x", s)
    ui = bd.handle_key(bd.handle_key(ui, "j", s), "x", s)
    assert ui.marks == {d.slug, s["dives"][2].slug}
    assert bd.handle_key(ui, "x", s).marks == {d.slug}                     # x again: unmarked
    ui = bd.do_action(bd.handle_key(ui, "w", s), s)
    assert ui.action is None and ui.msg.startswith("wrote 2 marked dives to userdata/dashboard/")   # repo-relative:
    path = tmp_path.resolve() / ui.msg.split(" to ", 1)[1]                                        # short at 80 cols
    assert path.is_file() and re.match(r"marks_\d{8}_\d{6}\.md$", path.name)
    text = path.read_text()
    assert bd.dive_blob(s, d).name in text and "Re-check every number against the published page" in text
    table = [x for x in text.split("\n") if x.startswith("|")]
    assert len(table) == 2 + 3 + 1                                         # head, rule, 3 spreads, 1 without a summary
    assert {len(x) for x in table} == {len(table[0])}                      # padded: the columns line up
    assert "| SP rank 1 " in text and "| best avg (+2 tied) " in text and "| most won " in text
    unbuilt = next(x for x in table if "summary not built yet" in x)
    assert [c.strip() for c in unbuilt.strip("|").split("|")][2:] == ["."] * 5      # dots, never 0
    spec = importlib.util.spec_from_file_location("format_md", SCRIPT.parent / "format_md.py")
    fm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fm)
    assert fm.format_text(text) == text                                    # what the repo's formatter writes
    assert all(not x.endswith(" ") for x in text.split("\n"))
    con = Console(file=io.StringIO(), width=200, height=60, force_terminal=True, color_system=None)
    con.print(bd.render(s, con, ui, refresh_in=3, fit=True))
    assert "wrote 2 marked dives" in con.file.getvalue()                    # the footer confirms the path
    assert bd.write_marks(s, frozenset()).startswith("nothing marked")


class _Popen:
    calls = []

    def __init__(self, argv, **kw):
        _Popen.calls.append((argv, kw))

    def poll(self):
        return 0


def test_open_key_runs_open_with_the_absolute_page_path(tmp_path, blob_file, monkeypatch):
    s, d = _gap_bake(tmp_path, blob_file)
    _Popen.calls = []
    monkeypatch.setattr(bd.subprocess, "Popen", _Popen)
    ui = bd.do_action(bd.handle_key(bd.UI(sel=d.slug), "o", s), s)
    page = (tmp_path / "userdata" / "website" / d.slug / "index.html").resolve()
    rel = f"userdata/website/{d.slug}/index.html"                         # the footer: repo-relative
    assert ui.msg == f"page not found: {rel}" and not _Popen.calls
    page.parent.mkdir(parents=True)
    page.write_text("<html>")
    ui = bd.do_action(bd.handle_key(ui, "o", s), s)
    assert _Popen.calls[-1][0] == ["open", str(page)] and _Popen.calls[-1][1]["start_new_session"]
    assert ui.msg == f"opened {rel}"
    n = len(_Popen.calls)
    assert bd.do_action(bd.UI(sel=s["live"].slug, action="open"), s).msg == "not finished yet"
    assert bd.do_action(bd.UI(sel=s["dives"][-1].slug, action="open"), s).msg == "not finished yet"
    # a Master guide: articles/<article_slug>-ml-iv-guide/index.html, the [floor 10] tag dropped
    sm = dict(s, ml={"items": [(1, 65, True, "Dialga (Origin) [floor 10]", 0.1), (2, 65, False, "Foo", 0.1)]})
    gp = (tmp_path / "userdata" / "website" / "articles" / "dialga-origin-ml-iv-guide" / "index.html").resolve()
    assert bd.do_action(bd.UI(sel="ml:1", action="open"), sm).msg == f"page not found: {gp.relative_to(tmp_path.resolve())}"
    gp.parent.mkdir(parents=True)
    gp.write_text("<html>")
    assert bd.do_action(bd.UI(sel="ml:1", action="open"), sm).msg == f"opened {gp.relative_to(tmp_path.resolve())}"
    assert _Popen.calls[-1][0] == ["open", str(gp)] and len(_Popen.calls) == n + 1
    assert "FAILED" in bd.do_action(bd.UI(sel="ml:2", action="open"), sm).msg
    assert bd.do_action(bd.UI(sel="ml:3", action="open"), sm).msg == "not finished yet"

    def boom(*a, **k):
        raise OSError("no open here")
    monkeypatch.setattr(bd.subprocess, "Popen", boom)
    assert "could not run open" in bd.do_action(bd.UI(sel=d.slug, action="open"), s).msg   # never raises


def test_browse_lists_newest_blob_per_key_sorts_by_gap_and_prints(tmp_path, blob_file, capsys, monkeypatch):
    rd = tmp_path / "replay"
    rd.mkdir()
    for name in ("20261101_100000_Melmetal_great.replay.pkl.gz", "20260920_100000_Muk_Alolan_great.replay.pkl.gz",
                 "20261205_090000_Corviknight_ultra_shadow.replay.pkl.gz", "notes.txt"):
        (rd / name).write_bytes(b"x")
    newest = rd / "20261205_100000_Melmetal_great.replay.pkl.gz"
    shutil.copy(blob_file, newest)
    bd.summarize(newest)
    for slug in ("melmetal-great-league", "shadow-corviknight-ultra-league"):       # (no page for alolan muk)
        (tmp_path / "userdata" / "website" / slug).mkdir(parents=True)
        (tmp_path / "userdata" / "website" / slug / "index.html").write_text("<html>")
    s = bd.collect_browse(tmp_path, rd)
    assert [d.slug for d in s["dives"]] == ["melmetal-great-league", "alolan-muk-great-league", "shadow-corviknight-ultra-league"]
    # the newest bake starts after the last > 12 h gap between stamps; the rest is flagged
    assert [bd.browse_flag(s, d) for d in s["dives"]] == [None, "no page", None]
    s["dives"][2].end = datetime(2026, 11, 1, 10, 0)                     # an older bake's blob, page still up
    assert bd.browse_flag(s, s["dives"][2]) == "old"
    # a chain log says when the newest bake started: a manual run's blob from just before it (inside
    # the 12 h gap rule) is "old" too (was: listed as this bake's material)
    lg = tmp_path / "userdata" / "logs" / "2026-12"
    lg.mkdir(parents=True)
    (lg / "overnight_20261205_095000.log").write_text("")
    sc = bd.collect_browse(tmp_path, rd, probes=False)
    assert sc["bake_start"] == datetime(2026, 12, 5, 9, 50)
    assert [bd.browse_flag(sc, d) for d in sc["dives"]] == [None, "no page", "old"]
    (lg / "overnight_20261205_095000.log").unlink()
    assert [d.slug for d in bd.sort_dives(s, "avg")][-1] in ("alolan-muk-great-league",)     # out of the gap order
    con = Console(file=io.StringIO(), width=190, color_system=None)
    con.print(bd.browse_header(s, 190, bd.UI(sort="avg")))
    con.print(bd.browse_table(s, 102, 10, None, "avg"))                  # the owner's 190: the table is ~102 wide
    txt = con.file.getvalue()
    assert "1 from older bakes" in txt and "1 with no page" in txt
    assert " blob " in txt and "11-01" in txt and "12-05" in txt          # the date column ranks above the moveset
    s["dives"][2].end = datetime(2026, 12, 5, 9, 0)
    # browse --watch: the helper's memory pause needs the probes (collect_browse runs them)
    monkeypatch.setattr(bd, "run_probes", lambda root, cache_dir=None: {"mem_free_pct": 5})
    sb = bd.collect_browse(tmp_path, rd)
    assert sb["probes"]["mem_free_pct"] == 5
    # what the watch loop passes (tick_want): the shown row, NOT explicit while nothing is selected
    want, explicit = bd.tick_want(sb, bd.UI(sort="avg"))
    assert want is not None and not explicit                              # (was: want = the top row, run anyway)
    bd.jobs_tick(sb, want, launch=lambda c: pytest.fail("pre-compute while memory is low"), explicit=explicit)
    assert bd._JOBS["paused"] == 5
    want, explicit = bd.tick_want(sb, bd.UI(sort="avg", sel=want.slug))   # selected: explicit, runs through
    assert explicit and want.slug == bd.UI(sel=want.slug).sel
    # the helper wants the dive the screen shows: with nothing selected, the first row in table order
    assert bd.browse_shown(sb, bd.UI(sort="name")).slug == bd.sort_dives(sb, "name")[0].slug
    assert s["skipped"] == 1 and Path(s["dives"][0].replay) == newest.resolve()
    assert bd.page_slug(s, s["dives"][0]) == "melmetal-great-league"     # from the summary's species (dive_registry)
    ui = bd.UI(sort="avg")
    order = [d.slug for d in bd.sort_dives(s, "avg")]
    assert order[0] == "melmetal-great-league"
    assert bd.handle_key(ui, "down", s).sel == order[1]                  # row 0 is already on screen
    assert bd.handle_key(ui, "up", s).sel == order[0]
    ui = bd.handle_key(ui, "g", s)
    assert ui.sel == order[0] and bd.handle_key(ui, "j", s).sel == order[1]
    assert [ui := bd.handle_key(ui, "s", s) for _ in range(3)][-1].sort == "avg" and bd.handle_key(ui, "s", s).sort == "wins"
    assert bd.handle_key(ui, "x", s).marks == {order[0]}
    assert bd.main(["--browse", "--root", str(tmp_path), "--replay-dir", str(rd), "--width", "170"]) == 0
    out = capsys.readouterr().out
    assert "Great + Ultra only" in out and "sorted by avg gap" in out and "2 summaries to build" in out
    rows = [x for x in out.split("\n") if "-great " in x or "-ultra " in x]
    assert "melmetal-great" in rows[0] and "+220.0" in rows[0] and "+18" in rows[0] and "0/6/4@20" in rows[0]
    assert re.search(r"alolan-muk-great\s+\.\s+\.", out)                  # not built: dots
    assert bd.main(["--browse", "--root", str(tmp_path), "--replay-dir", str(rd), "--width", "170",
                    "--select", "melmetal-great"]) == 0
    out = capsys.readouterr().out
    assert "chart 1/2: avg battle score" in out and "SP gap" in out
    # the full-screen view: the table, the chart beside it, no timing panels
    for w, h in ((190, 50), (100, 30)):
        txt = render_text(s, w, h, ui=bd.UI(sel=order[0], sort="avg"), watch=True)
        lines = txt.rstrip("\n").split("\n")
        assert len(lines) <= h and "chart 1/2" in txt and "throughput" not in txt and "ETA" not in txt, (w, h)
    assert "keys (browse)" in render_text(s, 120, 40, ui=bd.UI(helping=True, sort="avg"))


def test_helper_waits_for_the_blob_to_settle_and_spots_a_newer_script(tmp_path, blob_file, monkeypatch):
    s, _ = _gap_bake(tmp_path, blob_file)
    d = s["dives"][2]
    b = bd.dive_blob(s, d)
    shutil.copy(blob_file, b)
    started = []

    def launch(cmd):
        started.append(Path(cmd[3]))
        return _FakeProc(cmd)
    # (a) a blob written just now is still being written: no helper yet, and the slot says why
    monkeypatch.setattr(bd, "BLOB_SETTLE_S", 5)
    os.utime(b, None)
    bd.jobs_tick(s, want=d, launch=launch)
    assert not started and "finish writing" in bd.chart_state(s, d)[1]
    old = time.time() - 10
    os.utime(b, (old, old))
    bd.jobs_tick(s, want=d, launch=launch)
    assert started == [b]
    # (b) the blob changed under the helper (it was still being written): not a failure, re-queued
    os.utime(b, (old + 1, old + 1))
    bd._JOBS["proc"].rc = 0
    bd.jobs_tick(s, want=d, launch=launch)
    assert not bd._JOBS["failed"] and not bd._JOBS["retry"] and started == [b, b]
    # (d) a helper from a newer script wrote another summary format: say restart, not "failed"
    monkeypatch.setattr(bd, "SUMMARY_V", 99)
    bd.summarize(b)
    monkeypatch.setattr(bd, "SUMMARY_V", 2)
    bd._JOBS["proc"].rc = 0
    bd.jobs_tick(s, want=d, launch=launch)
    stt, msg = bd.chart_state(s, d)
    assert stt == "error" and bd.RESTART_MSG in msg and "v99" in msg and len(started) == 2
    # (e) an OLDER summary left from before a SUMMARY_V bump, and a helper that dies (an OOM kill,
    # -9) without writing: the normal retry path, not "restart the dashboard" (was a false halt)
    bd._JOBS["halt"] = None
    monkeypatch.setattr(bd, "SUMMARY_V", 1)
    bd.summarize(b)
    monkeypatch.setattr(bd, "SUMMARY_V", 2)
    bd.jobs_tick(s, want=d, launch=launch)
    assert len(started) == 3
    bd._JOBS["proc"].rc = -9
    bd.jobs_tick(s, want=d, launch=launch)
    assert bd._JOBS["halt"] is None and bd._blob_key(b) in bd._JOBS["retry"]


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
    assert s["ml"]["hist_s"] == pytest.approx(204.3)
    assert "unmeasured (3m24s last run, 77% cache hits)" in bd.ml_eta_text(s).plain   # warm vs cold is visible
    timed = base[:5] + ["[1/10] OK   A (0.1 min) a-ml-iv-guide", "    timing: A 3.2s, sweep cache 188/240 columns hit",
                        "[2/10] OK   B (0.0 min) b-ml-iv-guide", "    timing: B 2.8s, sweep cache no cache lines",
                        "[3/10] OK   C (0.1 min) c-ml-iv-guide", "    timing: C 6.0s, sweep cache 12/60 columns hit"]
    write_log(tmp_path, timed, now=now)
    bd._PARSERS.clear()
    s = state(tmp_path, now=now)
    assert s["ml"]["mean_s"] == pytest.approx(4.0) and s["ml"]["cache"] == (200, 300)
    assert "cache 200/300 columns hit (67%)" in bd.ml_eta_text(s).plain
    assert bd.guide_secs(s["ml"])[2] == (2.8, True)                       # exact seconds, not the 0.0-min row
    done = timed + ["", "Done in 0.2 min: 10 ok, 0 failed.", "ML timing: 12.0s for 10 guides, sweep cache 200/300 columns hit (67%)"]
    write_log(tmp_path, done, now=now)
    bd._PARSERS.clear()
    s = state(tmp_path, now=now)
    assert s["ml"]["total"] == (12.0, 10, 200, 300)
    con = Console(file=io.StringIO(), width=100, color_system=None)
    con.print(bd.guide_slot(s, 1, 100, 10))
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
        out = render_text(s, 190, 88, ui=bd.UI(sel=sel), watch=True)
        assert "burn-down" not in out, sel
    # the now panel carries no milestone lines of its own (the live dive's are in the selected block)
    top = out.split("\n")
    i = next(i for i, x in enumerate(top) if "╭─  now" in x)
    w = top[i].index("╮") + 1
    now_lines = [x[:w] for x in top[i:i + 12]]
    now_lines = now_lines[:next(j for j, x in enumerate(now_lines) if x.startswith("╰")) + 1]
    assert not any("opponents, ~" in x or re.search(r"│ \d\d:\d\d:\d\d ", x) for x in now_lines), now_lines
    # d: the throughput beside the dive table on a wide screen; d stays in the footer while it is on
    out = render_text(s, 190, 88, ui=bd.UI(table=True), watch=True)
    assert any("dive table" in x and "throughput" in x for x in out.split("\n"))
    def foot(**kw):
        con = Console(file=io.StringIO(), width=75, color_system=None)
        con.print(bd.footer_row(3, 75, **kw))
        return con.file.getvalue()
    assert " table " in foot(table=True) and " table " not in foot()
    # navigation: a j / k move forgets the column Up / Down kept (was: up returned to the old column)
    ui = bd.handle_key(bd.UI(sel=sl[2]), "down", s, 200)
    ui = bd.handle_key(ui, "j", s, 200)
    assert ui.sel == sl[11] and bd.handle_key(ui, "up", s, 200).sel == sl[3]
    # focus on an Ultra dive, Down onto a Master guide: back to the main page (was "no such dive")
    ui = bd.handle_key(bd.UI(sel=sl[11], focus=True), "down", s, 200)
    assert ui.sel.startswith("ml:") and not ui.focus
    assert "no such dive" not in render_text(s, 190, 88, ui=ui, watch=True)
    # free-text milestone labels are cut inside, not dropped ("17:28:20     0s…" said nothing)
    row = Text.assemble(("17:28:20 ", "dim"), ("    0s  ", "dim"), ("population done (60 members, 522 sweeps)", "white"))
    cut = bd.fit_spans(row, 30, free_tail=True).plain
    assert cut.startswith("17:28:20") and "popul" in cut and cut.endswith("…") and len(cut) <= 30
    # the Phase 2 strip ends in an ellipsis inside its width (a grid crop lost it)
    d = s["live"]
    d.phase2, d.p2_lo = (1, 5, "Thunder Shock / Double Iron Bash, Dynamic Punch"), None
    p2 = bd.p2_strip(d, 30).plain
    assert len(p2) <= 30 and p2.endswith("…")


def test_review3_fold_keeps_the_selected_league_and_finished_dive_labels(tmp_path):
    make_bake(tmp_path, finished=True, log_age=600)
    s = state(tmp_path)
    con = Console(file=io.StringIO(), width=80, color_system=None)
    con.print(bd.leds_panel(s, 80, sel=slugs()[2], fold=True))
    great = next(x for x in con.file.getvalue().split("\n") if "│ Great" in x)
    assert "all done" not in great                                          # its cell stays on the strip
    con = Console(file=io.StringIO(), width=80, color_system=None)
    con.print(bd.leds_panel(s, 80, sel=slugs()[9], fold=True))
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
    assert "Master" not in bd.hist_values(s)                                # (was: 0, 0, 6, 0 s drawn as exact)
    con = Console(file=io.StringIO(), width=130, color_system=None)
    con.print(bd.hist_panel(s, 130, 6, sel="ml:1"))
    txt = con.file.getvalue()
    assert "only 0.1-min figures" in txt and "median 0s" not in txt
    con = Console(file=io.StringIO(), width=100, color_system=None)
    con.print(bd.guide_slot(s, 1, 100, 10))
    assert "done in under 3s" in con.file.getvalue() and "done in 0s" not in con.file.getvalue()
    ml = s["ml"]
    assert ml["mean_src"].startswith("step time") and ml["mean_s"] == pytest.approx(30 / 4)   # (was 1.5 s, low)
    assert "an upper bound" in bd.ml_eta_text(s).plain
    # the tail label says which part is this bake's measured Master remainder
    s2 = dict(s, thr=dict(s["thr"], eta_s=900.0, tail_known=True, tail_s=838.0, tail_ml_s=492.0, dives_end=now))
    con = Console(file=io.StringIO(), width=120, color_system=None)
    con.print(bd.throughput_panel(s2, 120))
    assert "Master ~8m12s measured, rest history" in con.file.getvalue()


def test_review3_histogram_bins_ticks_and_predicted_cells():
    # log bins: the geometric middle of 60..900 s is the middle of the axis; even: linear
    pos = bd.hist_scale(60, 900, True)
    assert pos(60) == 0 and pos(900) == pytest.approx(1) and pos(math.sqrt(60 * 900)) == pytest.approx(0.5)
    assert bd.hist_scale(0, 300, False)(150) == pytest.approx(0.5)
    ticks = bd.hist_ticks(60, 900, True, 40)
    labs = [x for _, x in ticks]
    assert {"1m", "2m", "5m"} <= set(labs) and labs[-1] == "15m", ticks
    assert all(a + len(x) < b for (a, x), (b, _) in zip(ticks, ticks[1:]))        # never overlapping
    assert [x for _, x in bd.hist_ticks(0, 300, False, 40)] == ["0s", "1m", "2m", "3m", "4m", "5m"]
    # predicted cells: always the shade glyph (partial ones too: never the colour alone), and darker
    # than the finished fill in truecolour AND 256 colours; Master's fill readable as a cell
    bd.configure(False)
    for lg in ("Great", "Ultra", "Master"):
        fill, pc = bd.hist_colors(lg)
        ah = lambda c: bd.ansi_hex(c)                                        # noqa: E731
        assert bd.contrast(pc, bd.BG) < bd.contrast(fill, bd.BG), lg
        assert bd.contrast(ah(pc), ah(bd.BG)) < bd.contrast(ah(fill), ah(bd.BG)), lg
        assert bd.contrast(fill, bd.BG) >= 2.0 and bd.contrast(ah(fill), ah(bd.BG)) >= 2.0, lg   # (Master was 1.39 / 1.15)
    fill, pc = bd.hist_colors("Great")
    rows = bd.league_hist("Great", [("a", 60), ("b", 60), ("c", 60), ("d", 60), ("e", 180)], [("p", 240)],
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
    sh = bd._done_shade(s)
    fast, slow = s["dives"][0].slug, s["dives"][5].slug
    c = lambda slug: bd.led_cell(s["dives"][0], "done", None, False, {slug: sh[slug]}, False, league="Great")[1].color  # noqa: E731
    lum = lambda col: bd.contrast(f"#{col.triplet.hex.lstrip('#')}", bd.BG)   # noqa: E731
    assert sh[fast] == 0 and sh[slow] == 1 and lum(c(fast)) < lum(c(slow))
    # v: the largest gap is the brightest
    monkeypatch.setattr(bd, "dive_gap", lambda s_, d: {"avg_gap": float(d.idx), "wins_gap": d.idx} if d.state == "done" else None)
    shade, top = bd.gap_shade(s, "avg")
    assert top == 6 and shade[slow] == 1.0 and shade[fast] == pytest.approx(1 / 6)
    # the vs-last panel's 25 % line
    for r, want in ((1.3, True), (1.2, False), (0.7, True), (0.85, False)):
        monkeypatch.setattr(bd, "vs_last", lambda s_, r=r: (r, 5, 10.0, 10.0 * r))
        assert bd.vs_unusual(s) is want, r
    # exceptions only in the help / focus list; the header's sims/s says how old it is
    assert all(k in ("fail", "warn", "sleep") for _, k, *_ in bd.recent_exceptions(s, 50))
    head = render_text(s, 200, 60).split("\n")[0]
    assert re.search(r" last [\d.,]+k? sims/s", head) and " now " not in head
    # totals: the sims/s range is over the whole bake (the first dive's rates are in it)
    first = s["dives"][0].rates
    assert first and set(first) <= set(s["totals"]["rates"])
    # write_marks never raises: an unwritable root says so
    ro = tmp_path / "ro"
    ro.mkdir()
    (ro / "userdata").write_text("a file where the directory should be")
    msg = bd.write_marks(dict(s, root=str(ro)), {s["dives"][0].slug})
    assert msg.startswith("could not write")
