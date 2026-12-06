"""Replay-blob summaries: what the chart helper process writes, the cache, the helper job queue."""
import os
import subprocess
import sys
import time
from pathlib import Path

from . import config, textfmt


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
        sys.path.insert(0, str(config.SCRIPTS))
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
    return Path(cache_dir or config.CHART_CACHE) / (Path(blob).name + ".npz")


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
    return Path(cache_dir or config.CHART_CACHE) / "spreads" / f"{Path(blob).name}.m{int(mi)}.s{int(idx)}.npz"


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
        run = (f"  (helper running {textfmt.fmt_dur(time.time() - _JOBS['started'])})"
               if _JOBS["cur"] is not None and str(_JOBS["cur"]) == str(blob) and _JOBS["started"] else "")
        more = (f"  (pre-compute paused: memory {_JOBS['paused']}% free)" if _JOBS.get("paused") is not None
                else "  (another dashboard's chart helper is running; waiting for it)" if _JOBS.get("other")
                else f"  ({left - 1} more to pre-compute)" if left > 1 else "")
        return "loading", "loading chart..." + run + more
    return "missing", "no chart cached; --chart builds it (or --watch, in the background)"


def _helper_cmd(blob, cache_dir=None):
    return [sys.executable, str(config.ENTRY), "--_summarize", str(blob), "--_cache", str(cache_dir or config.CHART_CACHE)]


def _spread_cmd(blob, mi, idxs, cache_dir=None):
    return [sys.executable, str(config.ENTRY), "--_spread", str(blob), "--_cache", str(cache_dir or config.CHART_CACHE),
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
        return f"comparing...  (helper reading the replay blob, {textfmt.fmt_dur(time.time() - J['started'])})"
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
        return f"chart cache {config.CHART_CACHE} not writable\n(fix its permissions; restart to retry)  {last}"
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
        return f"chart helper timed out after {textfmt.fmt_dur(timeout)}\n({RETRY_HINT})"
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
        config.CHART_CACHE.mkdir(parents=True, exist_ok=True)
        fd = os.open(config.CHART_CACHE / "helper.lock", os.O_RDWR | os.O_CREAT, 0o644)
    except OSError:
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False
    J["lock"] = fd
    return True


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
                J["failed"][_blob_key(J["cur"])] = f"chart helper timed out after {textfmt.fmt_dur(HELPER_TIMEOUT)}\n({RETRY_HINT})"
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
    J["paused"] = free if free is not None and free < config.MEM_FREE_MIN else None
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
