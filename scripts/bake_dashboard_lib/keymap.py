"""The key table (KEYS) the footer, the help overlay and the dispatch tests are built from."""


KEY_OF = {"←": "left", "→": "right", "↑": "up", "↓": "down", "dn": "down", "enter": "\r", "tab": "\t"}   # a cap's word -> its key


# The key table: help and footer are built from it, and handle_key implements it (tests check
# that every key here is handled). (keys, ascii keys, footer label, help text). Keys whose help
# says "(not yet)" are reserved for the next pass and do nothing now.
KEYS = [("← →", "left right", "dive", "previous / next dive in this league's row"),
        ("↑ ↓", "up dn", "row", "the row above / below (Great, Ultra, Master; a league that wraps moves one screen line), same column"),
        ("j k", "j k", "all", "next / previous dive through the whole bake"),
        ("enter", "enter", "focus", "focus view of the selected dive (or the live one), with a large chart"),
        ("c", "c", "chart", "chart: avg battle score / matchups won; now {chart}"),
        ("m M", "m M", "set", "the chart's next / previous moveset"),
        ("b", "b", "bins", "histogram bins: log-spaced / evenly spaced; now {bins}"),
        ("d", "d", "table", "the dive table, in the bottom row's place; now {table}"),
        ("l", "l", "log", "log panel: {small} lines, large, hidden; now {log}"),
        ("t", "t", "thru", "throughput panel; now {thr}"),
        ("r", "r", "read", "re-read the log now"),
        ("f", "f", "fail", "the first failed dive"),
        ("g G", "g G", "ends", "first / last dive"),
        ("?", "?", "help", "this help (h too); any key closes it"),
        ("q", "q", "quit", "quit (in the focus view or here: back); esc: back, clear the selection; ctrl-c: quit from anywhere"),
        ("o", "o", "open", "open the selected finished dive's local page (macOS open)"),
        ("s", "s", "sort", "dive table order: bake order, duration, avg gap, wins gap, best spread's SP rank; now {sort}"),
        ("v", "v", "strip", "LED brightness and the SP gap board order: duration, avg gap, wins gap, best spread's SP "
                           "rank (log; a gap under 1.0 pt sorts last, dim), SP top-100 misses (SP = stat product), "
                           "SP fit; now {strip}"),
        ("x", "x", "mark", "mark / unmark the selected dive; {marks} marked"),
        ("w", "w", "write", "write the marked dives to userdata/dashboard/marks_<stamp>.md"),
        ("/", "/", "find", "type to jump: dives whose name holds the words, in order ('s ape' finds shadow-annihilape); "
                           "enter keeps the selection, esc goes back"),
        ("n N", "n N", "", "next / previous match of the last search"),
        ("p", "p", "compare", "compare popup: the best-avg spread against SP rank 1; p again: most won; esc / q closes"),
        ("i", "i", "swap", "the histograms in the chart's place (short screens); now {swap}"),
        ("e", "e", "burn", "focus view: the bake's burn-down chart on top; now {burn}"),
        ("u", "u", "mouse", "mouse on / off: off lets you drag to select text (Terminal.app: Cmd-R toggles mouse "
                            "reporting too, Fn-drag selects while it is on); now {mouse}"),
        ("+", "+", "gains", "a finished dive's gained / lost matchups in the details: best avg vs SP rank 1, again: "
                           "most won, again: off; now {gains}"),
        ("a", "a", "motion", "animation on / off (also --no-anim, BAKE_DASHBOARD_NO_ANIM=1); now {anim}"),
        ("[ ]", "[ ]", "hunt", "previous / next dive on the SP gap board (largest gap first; by wins gap / SP rank / "
                               "SP top-100 misses / SP fit while v shows them; from the top when the selection has no summary)"),
        ("tab", "tab", "flip", "back to the dive you jumped from; again: forth")]
# The footer and the help show the keys by family (KEYS keeps its order: the dispatch tests and the
# help's paging read it): move | view | chart | order | marks | system. A key not listed here sorts last.
FAMILIES = (("move", ("← →", "↑ ↓", "j k", "g G", "f", "/", "n N", "[ ]", "tab")),
            ("view", ("enter", "d", "l", "t", "i", "e")),
            ("chart", ("c", "m M", "+", "p", "b")),
            ("order", ("s", "v")),
            ("marks", ("x", "w", "o")),
            ("system", ("r", "a", "u", "?", "q")))
FAMILY_OF = {k: (i, j, name) for i, (name, ks) in enumerate(FAMILIES) for j, k in enumerate(ks)}


def by_family(keys):
    """KEYS (or BROWSE_KEYS) in display order: family by family, FAMILIES' order inside each."""
    return sorted(keys, key=lambda k: FAMILY_OF.get(k[0], (len(FAMILIES), 0, ""))[:2])


LATE_KEYS = ("o", "s", "v", "x", "w")   # (kept for the help's wording test: every key is always listed now)
