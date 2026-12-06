"""The dive table's order (s) and what browse mode shows."""

from . import textfmt, snapshot, summary, spgap, sitepages


def tick_sorted(s, order, rev=False):
    """sort_dives for the event path (a key, the wheel): it reads this tick's stat results, as the
    render does (board_order), so a keypress does no fresh file work once a frame has drawn."""
    on = summary._STAT["on"]
    summary._STAT["on"] = True
    try:
        return sort_dives(s, order, rev)
    finally:
        summary._STAT["on"] = on


# A click on a table header sorts by that column (again: reversed): header -> sort key. The s key
# cycles SORTS (and clears the reversal); a header sort outside SORTS goes back to SORTS[0] on s.
SORT_COLS = {"#": "bake", "lg": "league", "dive": "name", "state": "state", "time": "time", "avg+": "avg",
             "won+": "wins", "fit": "fit", "SP#": "rank", "last": "last", "x": "x", "sets": "sets", "pages": "pages", "MB": "mb", "peak/s": "peak"}
spgap.SORT_NAMES.update({"league": "league", "state": "state", "last": "last cold time", "x": "speed-up", "sets": "movesets",
                   "pages": "pages", "mb": "HTML MB", "peak": "peak sims/s"})
ASCENDING = {"bake", "league", "name", "state", "x"}   # the rest: largest first (x: fastest first = smallest ratio)


def sort_dives(s, order, rev=False):
    """The dives in table order: bake order (browse: s["dives"] as listed), or by a column (SORT_COLS):
    duration / avg gap / wins gap ... largest first, name / league / state ascending, speed-up fastest
    first; rev reverses that. Dives without the figure (not finished, no summary yet) always after
    them, in bake order. 'name': by species then league (browse)."""
    dives = list(s["dives"])
    if order in ("bake", None):
        return dives[::-1] if rev else dives
    if order == "name":
        out = sorted(dives, key=lambda d: (textfmt.short_slug(d.slug).removeprefix("shadow-"), d.league, d.slug))
        return out[::-1] if rev else out
    st_order = {"failed": 0, "running": 1, "waiting": 2, "done": 3}
    lg_order = {"Great": 0, "Ultra": 1, "Master": 2}

    def val(d):
        if order == "time":
            return d.minutes if d.state == "done" else None
        if order == "league":
            return lg_order.get(d.league, 3)
        if order == "state":
            return st_order.get(d.state, 4)
        if order == "last":
            h = s["history"].get("slugs", {}).get(d.slug) if "history" in s else None
            return h[0] if h else None
        if order == "x":
            sp = snapshot.speedup(d, s) if "history" in s else None
            return sp[3] if sp and not sp[2] and not d.slept else None
        if order == "sets":
            return d.phase2[1] if d.phase2 else None
        if order == "pages":
            return len(d.pages) or None
        if order == "mb":
            return sum(p[1] for p in d.pages) or None
        if order == "peak":
            return max(d.rates) if d.rates else None
        return spgap.gap_val(spgap.dive_gap(s, d), order)
    vals = {id(d): val(d) for d in dives}
    # browse: a blob with no page on the site (retired) goes last, out of the gap order
    gone = {id(d) for d in dives if s.get("browse") and order in ("avg", "wins", "rank") and sitepages.browse_flag(s, d) == "no page"}
    # 'rank': a deep best spread that beats SP rank 1 by under RANK_NOISE pts after the rest (noise)
    noisy = {id(d) for d in dives if order == "rank" and spgap.rank_noisy(spgap.dive_gap(s, d))}
    sign = (1 if order in ASCENDING else -1) * (-1 if rev else 1)
    return sorted(dives, key=lambda d: (id(d) in gone, vals[id(d)] is None, id(d) in noisy, sign * (vals[id(d)] or 0),
                                        d.idx or 0))


def browse_shown(s, ui):
    """The dive browse mode shows (its chart): the selected one, else the first row in table order."""
    order = sort_dives(s, ui.sort)
    return next((x for x in order if x.slug == ui.sel), None) or (order[0] if order else None)
