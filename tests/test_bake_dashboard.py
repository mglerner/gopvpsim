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
    for cache in (bd._LAYOUT, bd._PARSERS, bd._HISTORY):
        cache.clear()
    bd._PROBES[:] = [0.0, None]
    bd.configure(False)
    yield
    bd.configure(False)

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
    assert t["tail_known"] and t["tail_s"] == sum(x[1] for x in TAIL)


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


@pytest.mark.parametrize("age, proc, want", [(5, None, "running"), (700, None, "stalled"),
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
    if scenario == "mid" and h >= 24:
        assert s["live"].slug in out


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
    assert "quit" in out and slugs()[1] in out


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
    assert k(ui, "l", s).show_log is False and k(ui, "t", s).show_thr is False
    assert k(ui, "r", s).reread and not k(k(ui, "r", s), "", s).reread
    make_bake(tmp_path / "m", done=2)
    s2 = state(tmp_path / "m")
    u = k(bd.UI(), "\n", s2)
    assert u.focus and u.sel == s2["live"].slug                          # enter with no selection: the live dive
    assert k(bd.UI(), "j", s2).sel == s2["live"].slug


def test_read_key_through_a_pipe():
    for raw, want in [(b"\x1b[A", "k"), (b"\x1b[B", "j"), (b"\x1b", "\x1b"), (b"G", "G"), (b"Q", "q"), (b"\r", "\r")]:
        r, w = os.pipe()
        os.write(w, raw)
        try:
            assert bd.read_key(r) == want
        finally:
            os.close(r)
            os.close(w)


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
    assert ui.show_log is False and ui.show_thr is False
    assert len(calls) == 2                                               # the start, then r
    out = con.file.getvalue()
    assert "milestones" in out and "any key to go back" in out and "\x1b[?1049h" in out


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
    assert t["tail_s"] == sum(x[1] for x in TAIL)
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


def test_compaction_sheds_log_before_events(tmp_path):
    # the levels themselves: the log goes to 0 before the events do
    first_no_log = next(i for i, lv in enumerate(bd.LEVELS) if not lv["log"])
    first_no_ev = next(i for i, lv in enumerate(bd.LEVELS) if not lv["events"])
    assert first_no_log < first_no_ev
    make_bake(tmp_path, done=8, warnings=True)
    s = state(tmp_path)
    out = render_text(s, 120, 40)
    assert "events" in out                                               # pre-fix: events shed at 120x40
    (choice, bonus), = bd._LAYOUT.values()
    assert bd.LEVELS[choice]["events"] or bonus[0]
    out = render_text(s, 200, 60)
    assert len(out.rstrip("\n").split("\n")) >= 59                       # spare lines filled
    (choice, bonus), = bd._LAYOUT.values()
    assert choice == 0 and sum(bonus[:2]) > 0


def test_log_panel_hides_sweep_chatter_and_now_panel_does_not_repeat_it(tmp_path):
    log = make_bake(tmp_path, done=4)
    with open(log, "a") as f:
        for _ in range(30):
            f.write("[14:59:59]       sweep cache: 0/68 opponent columns hit\n")
    s = state(tmp_path)
    out = render_text(s, 200, 60)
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
            body = [r[1:-1][13:] for r in rows]           # past the padding and the 12-wide label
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
    for raw, want in [(b"\x1b[C", "j"), (b"\x1b[D", "k"), (b"\x1bOA", "k"), (b"\x1b[5~", "")]:
        r, w = os.pipe()
        os.write(w, raw)
        try:
            assert bd.read_key(r) == want
        finally:
            os.close(r)
            os.close(w)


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
