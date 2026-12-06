"""Side effects a key asks for: write the marks file, open a page, notify."""
import dataclasses
import subprocess
import time
from datetime import datetime
from pathlib import Path

from . import textfmt, input, uistate, summary, spgap, sitepages, plots, compare, finish


def marks_text(s, marks, when):
    """The marks file: a header saying where the numbers come from, then one row per spread kind
    (SP rank 1 / best avg / most won) of each marked dive, in table order of the bake."""
    picked = [d for d in s["dives"] if d.slug in marks]
    rows, files = [], []
    for d in picked:
        b = summary.dive_blob(s, d)
        g = spgap.gap_for_blob(b) if d.state == "done" else None
        name = textfmt.short_slug(d.slug)
        if g is None:
            if b is not None:
                files.append(f"- {b.name}: no summary")
            why = "not finished" if d.state != "done" else "no replay blob" if b is None else "summary not built yet"
            rows.append([name, why, spgap.NO_GAP, spgap.NO_GAP, spgap.NO_GAP, spgap.NO_GAP, spgap.NO_GAP])
            continue
        files.append(f"- {b.name}: avg with {summary.MODE_TEXT.get(g['mode'], g['mode'])}, {g['n_opp']} opponents x "
                     f"{g['n_scen']} shield scenarios" + (f"; SP fit {g['fit']:.2f}" if g.get("fit") is not None else ""))
        for k, label in plots.HL:
            iv, rank, avg, won = g["rows"][k]
            tie = f" (+{g['tied'][k]} tied)" if g["tied"].get(k) else ""
            rows.append([name, g["moveset"], label + tie, iv, str(rank), f"{avg:.1f}", str(won)])
    lines = [f"# Marked dives, {when:%Y-%m-%d %H:%M:%S}", "",
             "Numbers from the bake dashboard's chart summaries, moveset 1 (primary) only: avg = mean battle score "
             "over every shield scenario x opponent at L50; won = matchups won (score > 500) with PvPoke opponent "
             "IVs; SP rank 1 = highest stat product (ties by IV sum); best avg and most won take the lowest index "
             "on a tie (the tie count is shown); SP fit = Spearman rank correlation of SP rank with avg over every spread "
             "(1.00 = SP order is the score order). Replay files and settings:", ""] + (files or ["- (none)"]) + [
             "", "Re-check every number against the published page before using it.", ""]
    lines += textfmt.md_table(["dive", "moveset", "spread", "IVs", "SP rank", "avg", "won"], rows, right=(4, 5, 6))
    extra = [x for d in picked if d.state == "done" for x in compare.gains_md(s, d)]
    if extra:                                        # (only with summaries that keep the per-matchup scores)
        lines += ["", "## Gained and lost matchups against SP rank 1",
                  "", "Per marked dive, moveset 1: the matchups (opponent, shields focal v opponent) the spread wins and "
                  "SP rank 1 does not (gained), and the reverse (lost); scores are SP rank 1's, then the spread's."] + extra
    return "\n".join(lines) + "\n"


def write_marks(s, marks, now=None):
    """Write the marked dives to <root>/userdata/dashboard/marks_<YYYYmmdd_HHMMSS>.md; returns the
    footer message (the path, or why not). Never raises."""
    if not marks:
        return "nothing marked (x marks the selected dive)"
    if not any(d.slug in marks and d.state == "done" and spgap.gap_for_blob(summary.dive_blob(s, d)) for d in s["dives"]):
        return "nothing written: no marked dive has a chart summary yet (its numbers come from it)"
    now = now or datetime.now()
    try:
        out = Path(s["root"]).resolve() / "userdata" / "dashboard" / f"marks_{now:%Y%m%d_%H%M%S}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(marks_text(s, marks, now))
    except Exception as e:
        return f"could not write the marks: {type(e).__name__}: {e}"
    return f"wrote {len(marks)} marked dive{'s' if len(marks) != 1 else ''} to {sitepages.rel_path(s, out)}"


_OPENED = []                     # "open" processes launched (reaped on the next o)


def open_page(s, sel):
    """o: open the selected finished dive's page with macOS `open ABSPATH`, detached (never waits,
    never raises); returns the footer message."""
    for p in list(_OPENED):                          # reap earlier ones that have exited
        try:
            if p.poll() is not None:
                _OPENED.remove(p)
        except Exception:
            _OPENED.remove(p)
    path, why = sitepages.page_path(s, sel)
    if path is None:
        return why
    try:
        _OPENED.append(subprocess.Popen(["open", str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, start_new_session=True))
    except Exception as e:
        return f"could not run open: {type(e).__name__}: {e}"
    return f"opened {sitepages.rel_path(s, path)}"


def do_action(ui, s):
    """Carry out the side effect a key asked for (o: open, w: write the marks); the result goes to
    the footer for MSG_S seconds. handle_key stays pure: it only sets ui.action."""
    if not ui.action:
        return ui
    if ui.action == "open":
        sel = ui.sel if (ui.sel or "").startswith("ml:") else getattr(uistate.block_pick(s, ui.sel), "slug", None)
        msg = open_page(s, sel)
    elif ui.action == "write":
        msg = write_marks(s, ui.marks)
    else:
        msg = None
    return dataclasses.replace(ui, action=None, msg=msg, msg_at=time.time())


def notify(msg, bell_out=None, run=None):
    """A macOS notification (osascript, title "gopvpsim bake") and, with bell_out, the terminal bell.
    Detached; never raises. run: the Popen to use (tests)."""
    import json
    try:
        (run or subprocess.Popen)(["osascript", "-e", f'display notification {json.dumps(msg)} with title "gopvpsim bake"'],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    if bell_out is not None:
        input._write_seq(bell_out, "\a")


def outcome_line(s):
    """The chain's outcome in one line (the notification)."""
    f = finish.finish_info(s)
    if f["result"] == "success":
        return (f"SUCCESS: {f['n_done']}/{f['n_total']} dives" + (f", {f['ml_done']}/{f['ml_n']} guides" if f["ml_n"] else "")
                + (f" in {textfmt.fmt_dur(f['took'])}" if f["took"] is not None else ""))
    return f"FAILED: {f['why'] or 'the chain failed'}" + (f" ({f['n_failed']} dive{'s' if f['n_failed'] != 1 else ''} failed)" if f["n_failed"] else "")
