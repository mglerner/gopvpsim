"""collect(): everything the screen shows, as one dict, and the figures derived from it (chain state,
the ETA model, throughput, alerts)."""
import re
import statistics
import sys
import time
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

from . import config, textfmt, logparse, machine


def pace_flagged(own, used):
    """A league's own pace ratio is far enough (PACE_FLAG) from the one the ETA used to flag it."""
    return bool(used) and abs(own / used - 1) > config.PACE_FLAG


def collect(root=config.ROOT, log_path=None, now=None, probes=True, use_history=True):
    """Everything the screen shows, from files (and, when probes is True, machine probes;
    a dict injects them; False skips them). Read-only."""
    t0 = time.perf_counter()
    root = Path(root)
    now = time.time() if now is None else (now.timestamp() if isinstance(now, datetime) else float(now))
    now_dt = datetime.fromtimestamp(now)
    logs_dir = root / "userdata" / "logs"
    all_logs = logparse.chain_logs(logs_dir)
    log = Path(log_path) if log_path else (all_logs[-1] if all_logs else None)
    s = {"at": now, "now": now_dt, "root": str(root), "log": str(log) if log else None,
         "status": logparse.read_status(logs_dir / "overnight_status.txt"), "collect_error": None,
         "newest": bool(log and all_logs and logparse._same(log, all_logs[-1]))}
    if isinstance(probes, dict):
        pr = {**machine.PROBE_KEYS, **probes}
    elif probes:
        pr = machine.run_probes(root)
    else:
        pr = {}
    s["probes"] = pr
    p = logparse.parser_for(log) if log and log.exists() else None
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
    hist = logparse.history(all_logs, exclude=log) if use_history and all_logs else dict(logparse.NO_HISTORY)
    s["history"] = hist
    s["ml"] = ml_info(s, p, root, hist, now_dt)
    s["meta"] = meta_info(s, p, now_dt)
    s["thr"] = throughput(s, dives, hist, now_dt)
    s["totals"] = totals(dives, p)
    s["alerts"] = alerts(s)
    s["collect_ms"] = (time.perf_counter() - t0) * 1000
    return s


def step_rows(p):
    """The known chain steps in order (state 'pending' if not started) plus any unknown ones."""
    seen = {st.short: st for st in (p.steps if p else [])}
    rows = [seen.pop(short, None) or logparse.Step(prefix, short, state="pending") for prefix, short in config.STEPS]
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
                   and (p.last_ts is None or status["ts"] <= p.last_ts + timedelta(seconds=config.STATUS_SLACK)))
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
        why = f"FATAL {lab}" if status["kind"] == "FATAL" else f"at {logparse.short_step(lab)}"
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
        stall = config.DIVE_STALL_S if in_dive else config.STALL_S
        out["age"], out["in_dive"] = age, in_dive
        if age is None:
            out["result"] = "running"
        elif age > config.DEAD_S and alive is not True:
            out.update(result="dead", why=f"log silent {textfmt.fmt_dur(age)}", end=p.last_ts)
        elif age > stall:
            out.update(result="stalled", why=f"log silent {textfmt.fmt_dur(age)}" + (" inside a dive" if in_dive else ""))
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
    if n < config.LEAGUE_K:
        return float(config.LEAGUE_K)
    return 0.0 if n >= 2 * config.LEAGUE_K else config.LEAGUE_K * config.LEAGUE_K / n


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
    clamp = lambda r: min(config.SEED_CLAMP[1], max(config.SEED_CLAMP[0], r))         # noqa: E731
    raw = sum(a for a, _, _ in pairs) / sum(o for _, o, _ in pairs) if n else None
    ratio = clamp(raw) if n >= config.SEED_MIN_N else 1.0
    # A league's own ratio is shrunk toward the pooled one: (n x own + k x pooled) / (n + k), k =
    # k_eff(n) (fading to 0 at 2 LEAGUE_K dives), so its first dives nudge it rather than switch it (a switch at the 2nd Ultra dive used to
    # swing ~76 dives of ETA on two samples). A league with none of its own takes the pooled ratio
    # (extrapolated from the other league(s), which the screen says). Only once the pooled ratio is
    # calibrated (SEED_MIN_N dives): before that everything is unscaled.
    by = {}
    for a, o, lg in pairs:
        by.setdefault(lg, []).append((a, o))
    lg_ratio = {lg: (clamp((len(v) * sum(a for a, _ in v) / sum(o for _, o in v) + k_eff(len(v)) * ratio)
                           / (len(v) + k_eff(len(v)))), len(v)) for lg, v in by.items() if n >= config.SEED_MIN_N}

    def pred(d):
        h = table.get(d.slug)
        if h:
            if d.league in lg_ratio:
                return h[0] * lg_ratio[d.league][0], "last cold x ratio"
            return h[0] * ratio, ("last cold x ratio" if n >= config.SEED_MIN_N else "last cold, unscaled")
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
    t["warm"] = hit / tot if tot and hit / tot > config.WARM_RATIO else None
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
    t["calibrated"] = n_cal >= config.SEED_MIN_N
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
    t["pace_alt"], t["tail_missing"], t["tail_meta_s"] = {}, [], None
    # eta_split: the ETA's seconds by part, in order (the header's breakdown line): each league's
    # dives left (the live dive's rest in its league), "Meta" (the Meta Explorer step: None = no
    # history, not counted), "tail" (every other tail step that is counted). Its figures sum to eta_s.
    t["eta_split"] = []
    if chain["result"] in ("running", "stalled") and listed and (complete or s["n_done"] == s["n_total"]):
        secs = 0.0
        if live is not None:
            el = (now_dt - live.start).total_seconds() / 60 if live.start else 0
            t["live_est"] = live_p
            t["overshoot"] = el > live_p
            secs += max(live_p - el, 0) * 60
        by_lg = {live.league: secs} if live is not None else {}
        for d in waiting:
            by_lg[d.league] = by_lg.get(d.league, 0.0) + t["pred"][d.slug][0] * 60
        t["eta_split"] = [(lg, by_lg[lg]) for lg in ("Cup", "Great", "Ultra", "Master", "?") if lg in by_lg]
        meta_left = None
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
        # a running Meta Explorer step with no history counts at its live export rate (meta_info)
        meta_live = (s.get("meta") or {}).get("remaining_s")
        t["tail_missing"] = [st.short for st in others if st.short not in tail_hist
                             and not (st.short == "Meta Explorer" and st.state == "running" and meta_live is not None)]
        t["tail_known"] = not t["tail_missing"]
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
            if h is None and st.short == "Meta Explorer" and st.state == "running" and meta_live is not None:
                t["tail_meta_s"] = left_s = meta_live
            elif h is None:
                continue
            else:
                left_s = max(h - (now_dt - st.start).total_seconds(), 0) if st.state == "running" and st.start else h
            ts_ += left_s
            if st.short == "Meta Explorer":
                meta_left = left_s
            if not ml_seen:
                before_ml += left_s
        # a step with no history leaves itself out, not the whole tail: the known steps still count
        # (and the screen names the missing ones); only a tail with no history at all is none
        partial = len(t["tail_missing"]) < len(others)
        t["tail_s"] = ts_ if t["tail_known"] or partial else None
        if t["tail_s"] is not None:
            secs += ts_
        if any(st.short == "Meta Explorer" for st in tail):
            t["eta_split"].append(("Meta", meta_left if t["tail_s"] is not None else None))
        if tail:
            t["eta_split"].append(("tail", ts_ - (meta_left or 0.0) if t["tail_s"] is not None else None))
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
            out.append((sub[-1].end, sub[-1].end + timedelta(minutes=total), k, n_cal >= config.SEED_MIN_N or not table))
    _DRIFT.clear()
    _DRIFT[key] = out
    return out


def ml_info(s, p, root, hist, now_dt):
    """The chain's Master League IV-guide step: n (the step's own count, else the pool file's,
    else None), done / failed, state, the per-guide mean once ML_MIN_N have finished in this bake,
    the time left, and the history figure (with whether that chain was warm)."""
    pool = logparse.read_pool(Path(root) / config.ML_POOL)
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
        out["cold_n"], out["cold_from"] = mc[1], logparse.stamp_label(mc[4])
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
    if st and st.start and done >= config.ML_MIN_N and durs:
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


def meta_info(s, p, now_dt):
    """The running Meta Explorer step's progress, or None when it is not the running step: phase,
    blobs done / failed of n, the last finished blob, the mean seconds per blob so far and the
    export's time left at that rate (the page build after it is unmeasured: not in it)."""
    st = next((x for x in s["steps"] if x.short == "Meta Explorer"), None)
    if p is None or st is None or st.state != "running" or not st.start:
        return None
    me = p.meta
    # n: the export's own "exporting N blob(s)" line; a log from before that line existed falls
    # back on the dives this chain finished (--all --since <chain start> exports the newest blob
    # of each slug baked since then: one per finished dive, unless a slug's blob is older or extra)
    n, n_src = (me["n"], "export") if me["n"] is not None else (s["n_done"] or None, "dives")
    k = me["done"] + me["failed"]
    out = {"n": n, "n_src": n_src, "done": me["done"], "failed": me["failed"], "last": me["last"],
           "cur": me["cur"], "mean_s": None, "remaining_s": None}
    if me["wrote"]:
        out["phase"] = "page written"
    elif n and k >= n:
        out["phase"] = "manifest + page build"
    else:
        out["phase"] = "export + verify" if me["verified"] else "export"
    if k and me["last"]:
        # every blob's share of the step so far, failures and gaps included: step start to the
        # last finished blob over the blobs finished
        out["mean_s"] = (me["last"][0] - st.start).total_seconds() / k
        if n:
            run = max(0.0, (now_dt - me["last"][0]).total_seconds())     # the blob in progress so far
            out["remaining_s"] = max(0.0, (n - k) * out["mean_s"] - min(run, out["mean_s"])) if k < n else 0.0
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
        sys.path.insert(0, str(config.SCRIPTS))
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
    elif ch["result"] == "running" and ch.get("in_dive") and (ch.get("age") or 0) > config.DIVE_QUIET_S:
        yellow.append(f"log quiet: {textfmt.fmt_dur(ch['age'])} inside a dive (normally a line every few s; red at {textfmt.fmt_dur(config.DIVE_STALL_S)})")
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
    if pr.get("disk_free_gb") is not None and pr["disk_free_gb"] < config.DISK_MIN_GB:
        red.append(f"disk: {pr['disk_free_gb']:.0f} GB free")
    if pr.get("cache_age_h") is not None and pr["cache_age_h"] > config.CACHE_WARN_H:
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
                            f"(~{textfmt.fmt_dur(sum(w[1] for w in p.clock_warns))})")
            if p.gaps:
                bits.append(f"{len(p.gaps)} log gap{'s' if len(p.gaps) != 1 else ''} > 15 min, last {p.gaps[-1][0]:%a %H:%M}")
            yellow.append("sleep?: " + ", ".join(bits))
    if ch.get("status_orphan"):
        st = s["status"]
        yellow.append(f"status file: {st['kind']} at {logparse.short_step(st['label'])} {st['ts']:%a %H:%M}, matches no line of this log")
    if ch.get("skew"):
        yellow.append(f"clock skew: the log is {textfmt.fmt_dur(ch['skew'])} ahead of this clock; staleness from log timestamps")
    if pr.get("mem_free_pct") is not None and pr["mem_free_pct"] < config.MEM_FREE_MIN:
        yellow.append(f"memory: {pr['mem_free_pct']}% free")
    live = s["live"]
    if live and live.start and t.get("live_est") and not finished:
        el = (s["now"] - live.start).total_seconds() / 60
        if el > 3 * t["live_est"] and el > 10:
            src = (t.get("pred") or {}).get(live.slug, (None, None))[1] or "estimate"
            yellow.append(f"slow dive: {live.slug} {el:.0f} min, {el / t['live_est']:.1f}x its prediction "
                          f"(~{pred_shown(live, s)}, {src})")
    return [("red", x) for x in red] + [("yellow", x) for x in yellow]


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
    return bool(v and v[0] and v[1] >= config.SEED_MIN_N and (v[0] > VS_UNUSUAL or v[0] < 1 / VS_UNUSUAL))


def speedup(d, s):
    """(old minutes, source log, slept, new / old) for a finished dive with a last-cold time; None otherwise."""
    h = s["history"].get("slugs", {}).get(d.slug)
    if not h or not h[0] or d.minutes is None or d.state != "done":
        return None
    return h[0], h[1], h[2], d.minutes / h[0]


def pred_shown(d, s):
    """A dive's predicted duration as printed: for a last-cold-x-ratio prediction the product of the
    printed operands (the last cold time to the second x the ratio to 2 decimals: 16m42s x 0.338
    printed "~5m39s" beside "x0.34", whose product is 5m41s), else the model's minutes. One function,
    so the details line and the queue row of one dive never show two predictions 1 s apart."""
    sec, exact = pred_secs(d, s)
    return textfmt.fmt_secs(sec) if exact else textfmt.fmt_min(None if sec is None else sec / 60)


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


def guide_secs(ml):
    """{guide i: (seconds, exact)} of the finished ML guides that succeeded: their "timing:" lines
    when every finished guide printed one (in order), else the 0.1-min [n/N] figures (exact False)."""
    items, secs = ml.get("items") or [], ml.get("secs") or []
    exact = len(secs) >= len(items)
    return {it[0]: ((secs[k] if exact else it[4] * 60), exact) for k, it in enumerate(items) if it[2]}


def dive_secs(d):
    """A finished dive's duration in seconds: the ONE figure every panel prints for it (its log
    stamps, to the second; see Dive.minutes), or None."""
    return d.minutes * 60 if d is not None and d.minutes is not None else None


def nav_ids(s):
    """Every selectable cell in bake order: the dives, then the Master guides (when the ML step
    has a count and the dives list no Master League dive of their own)."""
    ids = [d.slug for d in s["dives"]]
    ml = s.get("ml") or {}
    if ml.get("n") and not ml.get("not_run") and not any(d.league == "Master" for d in s["dives"]):
        ids += [f"ml:{i}" for i in range(1, ml["n"] + 1)]
    return ids
