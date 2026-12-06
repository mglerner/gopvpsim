"""The live loop (watch), idle prefetch / prewarm, and the command line (main)."""
import argparse
import dataclasses
import io
import os
import select
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

from rich.console import Console
from rich.terminal_theme import TerminalTheme

from . import config, textfmt, input, theme, motion, hitmap, snapshot, uistate, pokedata, summary, ordering, panels, gapviews, details, actions, layout, browser, dispatch


def tick_want(s, ui):
    """(want, explicit) for jobs_tick from the watch loop: the dive on screen (browse: the shown
    row; bake view: dive_pick), explicit only when the owner selected it (ui.sel). With nothing
    selected the screen still shows a row / dive, but it was not chosen: it must not start a
    ~2 GB helper while memory is low."""
    want = ordering.browse_shown(s, ui) if s.get("browse") else uistate.dive_pick(s, ui.sel)
    return want, bool(ui.sel)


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
                    details.older_summary(s, d, load=True)
    except Exception:
        pass
    ids = [d for d in s["dives"] if d.state == "done"]
    k = next((i for i, d in enumerate(ids) if d.slug == ui.sel), None)
    near = sorted(ids[max(0, k - n):k + n + 1], key=lambda d: abs(ids.index(d) - k)) if k is not None else []
    try:
        bo = gapviews.board_order(s, gapviews.board_kind(ui.strip))
    except Exception:
        bo = []
    j = next((i for i, d in enumerate(bo) if d.slug == ui.sel), None)
    near += [d for d in (bo[max(0, j - 1):j + 2] if j is not None else bo[:1]) if d not in near]
    if not near:
        return
    lazy, pokedata.SPRITE_LAZY[0] = pokedata.SPRITE_LAZY[0], False
    try:
        for d in near:
            if pending():
                return
            try:
                b = summary.dive_blob(s, d)
                if b is not None and str(summary.summary_path(b)) not in summary._SUMS:
                    summary.load_summary(b)
                nm, sh_ = pokedata.dive_species(d)
                if nm and pokedata.SPR_LAST[0]:
                    pokedata.sprite_rows(nm, *pokedata.SPR_LAST[0][:2], sh_, pokedata.SPR_LAST[0][2])
            except Exception:
                pass
    finally:
        pokedata.SPRITE_LAZY[0] = lazy


def prewarm_alts(ui):
    """The UI states one key away whose page has another shape (d, /, i, t, l): their layouts are
    searched ahead on idle ticks (prewarm), so the first use of each is one render, not a search."""
    rep = dataclasses.replace
    return [rep(ui, table=not ui.table), rep(ui, search="" if ui.search is None else None), rep(ui, swap=not ui.swap),
            rep(ui, show_thr=not ui.show_thr), rep(ui, log_mode=uistate.LOG_MODES[(uistate.LOG_MODES.index(ui.log_mode) + 1) % len(uistate.LOG_MODES)])]


def prewarm(s, console, ui, refresh_in, pending=lambda: False):
    """--watch, on an idle tick: the layout search (_render_bake) for each shape in prewarm_alts not
    yet laid out at this screen size, its result kept in _LAYOUT["shapes"] only (the current page's
    own layout and the cross-frame block cache are left as they were). One shape per call at most,
    none while input waits; False when every alternate is laid out."""
    if s.get("browse") or ui.helping or ui.focus or "shapes" not in layout._LAYOUT:
        return False
    for alt in prewarm_alts(ui):
        if pending():
            return True
        if layout.layout_shape(s, console, alt, refresh_in is not None) in layout._LAYOUT["shapes"]:
            continue
        saved, on = dict(layout._LAYOUT), layout._XC.get("on")
        # (the frame on screen's hit geometry, bins and plots, is the click map: not the alternate's)
        frame0 = {k: dict(v) if isinstance(v, dict) else v for k, v in hitmap._FRAME.items()}
        n = len(layout._LAYOUT["shapes"])
        try:
            layout._XC["on"] = False
            summary._STAT["on"] = True
            layout.render(s, console, alt, refresh_in)
        except Exception:
            pass
        finally:
            layout._XC["on"], summary._STAT["on"] = on, False
            for k, v in frame0.items():
                if isinstance(v, dict) and isinstance(hitmap._FRAME.get(k), dict):
                    hitmap._FRAME[k].clear()
                    hitmap._FRAME[k].update(v)
                else:
                    hitmap._FRAME[k] = v
            shapes = layout._LAYOUT.get("shapes", saved.get("shapes"))
            layout._LAYOUT.clear()
            layout._LAYOUT.update(saved)
            layout._LAYOUT["shapes"] = shapes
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
    snap_now = snap_now or snapshot.collect
    snap = snap_now()
    keys = source is None and sys.stdin.isatty()
    saved = None
    if keys:
        import termios
        import tty
        saved = termios.tcgetattr(sys.stdin)
    ui = ui or uistate.UI()
    out = mouse_out if mouse_out is not None else (console.file if keys else None)
    clicker = input.Clicker(clock)
    mouse_on = False
    anim0 = motion.ANIM["on"]
    motion.ANIM.update(watch=True, clock=clock)
    ui = dataclasses.replace(ui, anim=ui.anim and anim0)
    motion.ANIM["on"] = ui.anim
    pokedata.SPRITE_LAZY[0] = True
    layout._XC.update(on=True, base=None, blocks={})
    pokedata.gm_index()                                       # the gamemaster: read once, before the first frame
    pokedata.registry_species()                               # (and the dive registry: an LED hover reads it)
    last_sel, last_key, result, notified = -1e9, -1e9, snap["chain"]["result"], False
    done0 = {d.slug for d in snap["dives"] if d.state == "done"}
    if result in ("success", "failed"):              # started on a finished chain: its banner first
        ui = dataclasses.replace(ui, fin_up=True)
        motion.fx_start("finish")

    def _stop(signum, frame):                        # kill / tmux kill-pane: leave like Ctrl-C does
        raise KeyboardInterrupt
    term = out if out is not None else (console.file if keys else None)
    susp = {"on": False}
    wake = os.pipe() if keys else None               # SIGCONT -> the loop's select wakes and redraws at once

    def _tstp(signum, frame):                        # Ctrl-Z: the shell gets its terminal back (mouse off, the
        susp["on"] = True                            # normal screen, the cursor, cooked mode), THEN we stop
        input._write_seq(term, (input.MOUSE_OFF if mouse_on else "") + input.ALT_OFF)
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
            input._write_seq(term, input.ALT_ON + (input.MOUSE_ON if mouse_on else ""))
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
        summary._STAT["on"] = True                           # the render reads this tick's stat results, not the disk
        try:
            return layout.frame(snap, console, ui_, refresh, shimmer=True)
        finally:
            summary._STAT["on"] = False

    def pending():                                   # input is waiting: never block it on optional work
        return keys and bool(select.select([sys.stdin], [], [], 0)[0])

    def refresh():                                   # the footer's countdown on the WALL second, so it and the
        return every - (int(time.time()) - int(snap["at"]))   # header clock roll over together: one rebuild a second

    def next_second():                               # the idle tick lands just after the wall second rolls over
        return time.monotonic() + (1.0 - time.time() % 1.0) + 0.002

    def later(lines, hits):                          # deferred work after an event's frame: the exact layout (the
        if layout._XC.get("approx") and not pending():      # frame kept the last one), then a sprite asked for; each
            layout._XC.update(approx=False, exact=True)     # redrawn, each skipped while input waits
            try:
                lines, hits = draw(ui, refresh())
            finally:
                layout._XC["exact"] = False
            lv.update(hitmap.Lines(lines), refresh=True)
        if pokedata._SPR_TODO:                                # the frame asked for its sprite: decoded now and drawn,
            if pending():                            # unless input waits (the next frame asks again)
                pokedata._SPR_TODO.clear()
            elif pokedata.sprite_work(2):
                layout._xdrop("sel")                        # (only the block that draws the sprite is redrawn)
                lines, hits = draw(ui, refresh())
                lv.update(hitmap.Lines(lines), refresh=True)
        return lines, hits

    try:
        if keys:
            tty.setcbreak(sys.stdin.fileno())
        t0 = time.perf_counter()
        lines, hits = draw(ui, every)
        hitmap._PERF.append(((time.perf_counter() - t0) * 1000, None))
        with Live(hitmap.Lines(lines), console=console, screen=True, auto_refresh=False, vertical_overflow="crop") as lv:
            if out is not None and ui.mouse:
                input._write_seq(out, input.MOUSE_ON)
                mouse_on = True
            next_tick = next_second()
            idle_at, fx_gap = None, 1.0 / motion.FX_FPS
            while True:
                got, t_in = [], None
                if source is not None:
                    k = source()
                    got = list(k) if isinstance(k, list) else [k] if k else []
                else:
                    wait = max(0.0, next_tick - time.monotonic())
                    if ui.flash:                     # wake when a flashing marker is due to stop
                        wait = min(wait, max(0.0, ui.flash[1] - time.time()))
                    if motion.fx_active():                  # an effect runs: the next frame in fx_gap s
                        wait = min(wait, fx_gap)
                    if idle_at is not None:          # deferred work (later()) once input pauses
                        wait = min(wait, max(0.0, idle_at - time.monotonic()))
                    if keys:
                        ready = select.select([sys.stdin, wake[0]], [], [], wait)[0]
                        if wake[0] in ready:         # back from Ctrl-Z: drained, and a frame below
                            os.read(wake[0], 64)
                        if sys.stdin in ready:
                            got = input.read_keys(sys.stdin.fileno())
                            t_in = time.perf_counter()
                    else:
                        time.sleep(wait)
                    if not got and idle_at is not None and time.monotonic() >= idle_at:
                        idle_at = None               # input paused: the deferred work, then wait again
                        lines, hits = later(lines, hits)
                        if time.monotonic() < next_tick and not motion.fx_active():
                            continue
                tick = source is not None or time.monotonic() >= next_tick or susp.pop("redraw", False)
                if tick:
                    next_tick = next_second() if source is None else time.monotonic() + input.IDLE_S
                    summary._STAT["t"].clear()                   # a tick: the render stats the files afresh
                    summary._STAT["gen"] += 1
                before = ui
                reread = False
                last = layout._LAYOUT.get("last")               # the arrows follow the strip as drawn (folded?)
                fold = bool(last) and layout.LEVELS[last[1]]["fold"]
                for ev in input.coalesce(got) or [""]:         # every event of the read, then one frame
                    if isinstance(ev, input.MouseEv):
                        tg = hitmap.hit_at(hits, ev.x, ev.y)
                        tg = (ev.x, ev.y) if tg is None or tg[0] == "plot" else tg
                        evs = clicker.feed(ev, tg)
                    else:
                        evs = [ev]
                    for e in evs:
                        if isinstance(e, input.MouseEv) and e.kind in ("click", "double") and tg and isinstance(tg[0], str):
                            motion.fx_start("click", tg)     # click feedback: the clicked thing flashes
                        elif not isinstance(e, input.MouseEv) and e and ui.search is None and not ui.helping:
                            tk = clock()             # key feedback: its footer cap flashes (not a held key)
                            kf = dispatch.key_flash(e, tk, last_key)
                            last_key = tk
                            if kf is not None:
                                motion.fx_start("click", kf)
                        ui = actions.do_action(dispatch.handle_event(ui, e, snap, hits, console.width, fold), snap)
                        reread = reread or ui.reread
                        if ui.quit:
                            break
                    if ui.quit:
                        break
                if ui.quit:
                    break
                ui = dataclasses.replace(ui, reread=reread)
                motion.ANIM["on"] = ui.anim
                if not ui.anim:
                    motion._FX.clear()
                if ui.sel != before.sel:             # motion: the chart draws in, a long jump glides
                    tnow = clock()
                    if tnow - last_sel >= motion.FAST_S:
                        motion.fx_start("draw", ui.sel, tnow)
                        ids = snapshot.nav_ids(snap)
                        if before.sel in ids and ui.sel in ids and abs(ids.index(ui.sel) - ids.index(before.sel)) >= motion.GLIDE_MIN:
                            motion.fx_start("glide", (before.sel, ui.sel), tnow)
                    else:                            # moving fast (a held arrow): instant, no effect
                        motion._FX.pop("draw", None)
                        motion._FX.pop("glide", None)
                    last_sel = tnow
                if out is not None and ui.mouse != mouse_on:   # u: mouse reporting on / off
                    input._write_seq(out, input.MOUSE_ON if ui.mouse else input.MOUSE_OFF)
                    mouse_on = ui.mouse
                if ui.flash and ui.flash[1] <= time.time():
                    ui = dataclasses.replace(ui, flash=None)
                if tick and charts:                  # the chart helper wants the dive on screen first
                    want, explicit = tick_want(snap, ui)
                    summary.jobs_tick(snap, want, explicit=explicit)
                if ui.reread or (tick and time.time() - snap["at"] >= every):
                    try:
                        snap = snap_now()
                    except Exception as e:           # a half-written file mid-read: keep the last snapshot
                        snap = dict(snap, at=time.time(), collect_error=f"{type(e).__name__}: {e}")
                    tick = True
                    done1 = {d.slug for d in snap["dives"] if d.state == "done"}
                    new = [d for d in snap["dives"] if d.slug in done1 - done0]
                    if new and done0:                # motion: a dive finished: its LED fades in, a ripple runs
                        motion.fx_start("ripple", max(new, key=lambda d: d.idx or 0).slug)
                    done0 = done1
                    res = snap["chain"]["result"]
                    if res in ("success", "failed") and result in ("running", "stalled"):
                        ui = dataclasses.replace(ui, fin_up=True)   # the chain ended while we watched
                        motion.fx_start("finish")
                        if notify_on and not notified:
                            actions.notify(actions.outcome_line(snap), out if bell else None, notify_run)
                            notified = True
                    result = res
                anim_frame = motion.fx_active()
                if not tick and ui == before and not anim_frame:   # nothing to show (a release, a hover on nothing)
                    continue
                t0 = time.perf_counter()
                lines, hits = draw(ui, refresh())
                t1 = time.perf_counter()
                lv.update(hitmap.Lines(lines), refresh=True)
                t2 = time.perf_counter()
                hitmap._PERF.append(((t1 - t0) * 1000, (t2 - t_in) * 1000 if t_in is not None else None))
                # effects: at most FX_FPS, and a frame interval at least 2.5x the last frame's cost, so the
                # loop is idle (reading input) most of the time even while something animates
                fx_gap = max(1.0 / motion.FX_FPS, 2.5 * (t2 - t0))
                if layout._XC.get("approx") or pokedata._SPR_TODO:   # the exact layout / a sprite: deferred, not in front of input
                    if source is not None:           # (tests: at once)
                        lines, hits = later(lines, hits)
                    else:
                        idle_at = time.monotonic() + input.IDLE_WORK_S
                if tick and not pending():           # idle: the selection's neighbours read ahead (their summaries,
                    prefetch(snap, ui, pending)      # their sprites), never redrawn for, stopped by any input
                if tick and not pending():           # ... and the layouts one key away (d, /, i, t, l)
                    prewarm(dict(snap, now=datetime.now()), console, ui, refresh(), pending)
    except KeyboardInterrupt:
        pass
    finally:
        if mouse_on or (out is not None and keys):
            input._write_seq(out, input.MOUSE_OFF)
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
        motion.ANIM.update(on=anim0, watch=False, clock=time.monotonic)
        motion._FX.clear()
        pokedata.SPRITE_LAZY[0] = False
        layout._XC.update(on=False, base=None, blocks={})
        summary._STAT.update(on=False, t={})
        try:
            summary.jobs_stop()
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
        return None, f"{name!r} matches {len(hits)} dives: " + ", ".join(textfmt.short_slug(x) for x in hits[:6]) + (" ..." if len(hits) > 6 else "")
    return None, f"no dive named {name!r} in this bake" + (f" (e.g. {textfmt.short_slug(slugs[0])})" if slugs else "")


def browse_main(args):
    """--browse: full screen with --watch (summaries built in the background, as in the bake view),
    else the sorted table printed once (with --select, that dive's chart; --chart builds it)."""
    def snap():
        return browser.collect_browse(args.root, args.replay_dir)
    if args.watch is not None:
        console = Console(**{k: v for k, v in (("width", args.width), ("height", args.height)) if v})
        watch(console, max(1, args.watch), snap, ui=uistate.UI(sort="avg"))
        return 0
    s = snap()
    sel = None
    if args.select:
        sel, why = resolve_slug(s["dives"], args.select)
        if sel is None:
            print(why, file=sys.stderr)
            return 2
        d = next(x for x in s["dives"] if x.slug == sel)
        st, sm = summary.chart_state(s, d)
        if args.chart and (st == "missing" or (st == "ok" and summary.summary_old(sm))):    # (an older one: rebuilt too)
            err = summary.build_summary(summary.dive_blob(s, d))
            if err:
                summary._JOBS["failed"][summary._blob_key(summary.dive_blob(s, d))] = err
    ui = uistate.UI(sel=sel, sort="avg", chart=args.chart or 1, ms=max(0, args.moveset - 1))
    console = Console(**{k: v for k, v in (("width", args.width), ("height", args.height)) if v})
    console.print(layout.render(s, console, ui, fit=bool(args.height)))          # (--height: the page compacts to fit)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only dashboard for the overnight bake.")
    ap.add_argument("--watch", nargs="?", type=int, const=5, default=None, metavar="N",
                    help="live full screen; re-read the data every N s (default 5), clock every 1 s; h or ? there for keys")
    ap.add_argument("--oneline", action="store_true", help="one plain line (tmux status bar)")
    ap.add_argument("--html", nargs="?", const="", default=None, metavar="FILE",
                    help="write the full layout as a standalone HTML page (default: userdata/dashboard/bake-dashboard-<stamp>.html)")
    ap.add_argument("--ascii", action="store_true", help="ASCII-only boxes, bars and LEDs")
    ap.add_argument("--root", default=str(config.ROOT), help="repo root, or a fake bake directory (default: this repo)")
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
        for out in summary.spread_scores(args._spread, args._mi, [int(x) for x in args._idx.split(",") if x], args._cache):
            print(out)
        return 0
    if args._summarize:                              # the chart helper: one blob -> one summary, low priority
        try:
            os.nice(10)
        except (OSError, AttributeError):
            pass
        try:
            print(summary.summarize(args._summarize, args._cache, summary._repo_pretty()))
        except OSError as e:                         # the cache dir (or the blob's stat) failed
            print(f"{type(e).__name__}: {e}", file=sys.stderr)
            return summary.RC_CACHE if Path(args._summarize).exists() else 1
        return 0
    theme.configure(args.ascii)
    motion.ANIM["on"] = not (args.no_anim or os.environ.get("BAKE_DASHBOARD_NO_ANIM", "") not in ("", "0"))
    if args.oneline:
        print(panels.oneline(snapshot.collect(args.root, args.log)))
        return 0
    if args.browse:
        return browse_main(args)
    if args.watch is not None and args.html is None:
        console = Console(**{k: v for k, v in (("width", args.width), ("height", args.height)) if v})
        watch(console, max(1, args.watch), lambda: snapshot.collect(args.root, args.log), notify_on=not args.no_notify, bell=args.bell)
        return 0
    sel = args.focus or args.select
    s = snapshot.collect(args.root, args.log)
    if sel:
        sel, why = resolve_slug(s["dives"], sel)
        if sel is None:
            print(why, file=sys.stderr)
            return 2
    ui = uistate.UI(sel=sel, focus=bool(args.focus), chart=args.chart or 1, ms=max(0, args.moveset - 1))
    if args.chart and sel:
        d = next((x for x in s["dives"] if x.slug == sel), None)
        st, sm = summary.chart_state(s, d) if d else ("none", None)
        if st == "missing" or (st == "ok" and summary.summary_old(sm)):        # (an older one: rebuilt too)
            err = summary.build_summary(summary.dive_blob(s, d))
            if err:
                summary._JOBS["failed"][summary._blob_key(summary.dive_blob(s, d))] = err
    if args.html is not None:
        if args.html:
            out = args.html
        else:                                        # not the current directory: the repo's userdata/dashboard/
            d_ = Path(args.root) / "userdata" / "dashboard"
            d_.mkdir(parents=True, exist_ok=True)
            out = str(d_ / time.strftime("bake-dashboard-%Y%m%d-%H%M.html"))
        rec = Console(record=True, width=args.width or 200, height=100_000, file=io.StringIO(),
                      force_terminal=True, color_system="truecolor")
        rec.print(layout.render(s, rec, ui, fit=False))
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
    console.print(layout.render(s, console, ui, fit=fit))
    return 0
