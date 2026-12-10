"""Read-only Rich dashboard for the overnight bake (scripts/overnight_redive.sh).

    scripts/bake_dashboard.py                 # print the full layout once
    scripts/bake_dashboard.py --watch [N]     # live full screen; data re-read every N s (default 5),
                                              #   clock and the live pulse every 1 s
    scripts/bake_dashboard.py --oneline       # one plain line (tmux status bar, quick check)
    scripts/bake_dashboard.py --html [FILE]   # the full layout as an HTML page (default: userdata/dashboard/)
    scripts/bake_dashboard.py --ascii         # ASCII-only boxes, bars and LEDs
    scripts/bake_dashboard.py --root DIR      # another repo root / a fake bake directory (tests)
    scripts/bake_dashboard.py --log FILE      # a specific wrapper log (default: the newest one)
    scripts/bake_dashboard.py --width W --height H   # force the size (tests, --html)
    scripts/bake_dashboard.py --focus SLUG    # print one dive's focus view once
    scripts/bake_dashboard.py --select SLUG   # print once with that dive selected (the selected-dive block)
        ... --chart [2] [--moveset K]         #   and build its chart summary first if it is not cached
    scripts/bake_dashboard.py --browse [--replay-dir DIR] [--watch] [--select SLUG]
                                              # the finished dives' replay blobs by stat-product gap (below)

Keys (--watch; the table is KEYS, the footer and the help overlay are built from
it): Left / Right the previous / next dive in the selected dive's league row
(clamped at its ends), Up / Down one LED line up / down keeping the column (a
league that wraps moves one screen line; Master guide cells are selectable),
j / k next / previous through the whole bake (with the dive table on and sorted: through the
table's order), g / G first / last dive, f the
first failed dive, Enter the focus view of the selected dive (or of the live
one), Esc back / clear the selection, c switches the chart (avg battle score /
matchups won), m / M the chart's next / previous moveset, b log / even
histogram bins, d the dive table in place of the bottom row, l cycles the log
panel 3 lines -> large -> hidden, t the throughput panel, r re-read now, h or ?
the help overlay, q quit (or back out of a view), s the dive table's order
(bake order, duration, avg gap, wins gap; the LED strip keeps bake order), v what
the LED brightness encodes (duration, avg gap, wins gap, SP top-100 misses, SP fit; the SP gap
board follows it), x mark / unmark the
selected dive (in memory), w write the marks to userdata/dashboard/marks_<stamp>.md
(a padded markdown table: each marked dive's SP rank 1 / best avg / most won
spreads, with the replay files the numbers came from), o open the selected
finished dive's local page (macOS `open` on the absolute userdata/website/<slug>/
index.html, or the Master guide's articles/<slug>-ml-iv-guide/; detached; the
footer says what happened or why not), [ / ] the previous / next dive on the SP gap
board (its order: largest gap first), Tab back to the dive you jumped from (a
jump: anything but an arrow, j / k or the wheel; again: forth), + the gained / lost
matchups, p the compare popup (neither ever compares SP rank 1 with itself: said
instead). The footer keys answer: a pressed key's cap flashes, a mode away from its
default draws its cap solid, a key that cannot act on this dive is faint; keys are shown by family
(move | view | chart | order | marks | system, a faint bar between families: FAMILIES), the same in
--browse's footer and under headings in the help. Ctrl-C quits from anywhere and restores the terminal. A read is parsed into a list of keys, so
coalesced arrows (a held key) each count. Ctrl-Z gives the shell its terminal back (mouse
reporting off, the normal screen, the cursor, cooked mode) before the process stops; fg takes it
again (the alternate screen, the mouse) and redraws at once.

Mouse (--watch): modes 1000 (clicks, the wheel), 1002 (drags) and 1006 (SGR reports) are
turned on, and 1003 (plain motion: hover) is asked for too. Terminal.app is believed NOT to
report 1003; that is UNVERIFIED (no terminal in the sandbox the dashboard was written in). Without
it hover never fires outside a drag: the LED caption preview, the histogram bar readout and the
chart crosshair then show only while a button is held; clicks, double-clicks, the wheel and drags
are unaffected.

Panels (a tall wide terminal, top to bottom):
  header band   title, dives done / total + ML guides done / total, a meter
                and percent, ETA (a duration and a clock time; "excl. Master"
                while the Master step is unmeasured), elapsed, current sims/s,
                current chain step, a live clock; then the attention line (a
                green all-clear, else red / yellow chips; when they do not fit
                on one line the yellow ones lose their detail, then each red
                chip gets a line). When the chain has ended it shows SUCCESS or
                FAILED instead of the ETA (never shed, even at 60 columns).
  dives (LEDs)  one LED per dive, one row per league (Great / Ultra / Master),
                a gap every 10 (dropped when that keeps a league on one row):
                waiting sockets, the next dive, the live dive (white, it
                breathes in --watch), done (in the league's hue, Great #1565C0,
                Ultra #F9A825, Master #6A1B9A, dim = fast -> bright = slow),
                heavy waiting dives (predicted >= 2x the league median), done
                with warnings (lemon triangle), failed (red cross). Glyphs
                differ too, so nothing rests on colour alone. Master has one
                cell per ML IV guide of the chain's ML step (waiting until it
                runs; the count comes from the step's own line, else from
                opponent_pools/master_top60.txt read as run_iv_guides.py reads
                it, else "Master ?"). League text tints are >= 4.5:1 on the page.
  now           the live dive (slim): slug, i/N, elapsed against its
                prediction, the current stage, a Phase 2 moveset strip, a bar
                from the last "sim progress" line, and on wide screens its Phase
                1 screening result (no milestone lines: the selected block has
                them). In a mirror-slayer dive Phase 2 [1/N] carries the whole
                mirror pass and [2..N/N] print in the same second: one
                "batched" step. In the tail steps: the step, ML guide progress,
                Meta Explorer progress (phase, blobs exported / total, the one
                in progress, the last finished, s/blob, export ETA).
                Its bottom border is a progress rail: elapsed / predicted (the
                label keeps "~" and "predicted"; WARN and "over by" past it),
                or the ML guides / Meta Explorer blobs done.
  chain steps   the dives step and each tail step with durations as they
                finish (history durations, faint, for the ones still to run);
                two columns on wide screens.
  selected dive the selected dive (else the newest finished one, else the live
                one). A finished dive: one of its page's two headline scatters
                against stat-product rank (1 = best, at the right), avg battle
                score or matchups won, one braille dot per IV spread, glyphs
                for SP rank 1, the best average, the most matchups won, slayer
                IVs ("charts" below), and a details column beside it: gameplay
                first (identity card, SP gap, gains; the best-avg / SP#1 IVs only
                when no full legend is beside it), a rule, then the bake rows (its
                time and "at today's ratio" prediction, last cold time, where its
                time went, Phase 1, milestones). Until its summary exists: the
                plot's empty frame with "loading chart..." in it. A waiting dive: its predicted
                duration, start and end, and the queue around it; live / failed:
                its time against the prediction, milestones, the failure.
  bottom row    dive durations: one histogram per league (log bins; b: even),
                finished dives solid, waiting dives in a darker shade glyph at
                their predicted time, the selected dive's bar marked with its
                time, the league median marked, the dives predicted at the
                league estimate counted on a line of their own. Throughput, one
                line each: the ETA ("EXCLUDES a cold Master bake" on a row of
                its own while the Master step is unmeasured; while a league's own
                pace differs from the ratio it is predicted with, the end at its own pace,
                "likely low" in warning colour beyond 10 %), pace (mean, median, last 10), the ETA by league (with its
                ratio and n), when Ultra / Master start, one whole-bake time
                bar, one drift line, one totals line ("last N sims/s" in the
                header is the newest sim batch, not an average); spare rows add
                output, the slowest dives (and the ETA model only when it is
                unscaled, clamped or warm). Vs last cold bake (headline only):
                only when this bake runs > 25 % faster or slower than the last
                cold one (n >= 2), else one line in the throughput. SP gap board
                (>= 170 columns, once a dive has a chart summary; shed first): the
                summarised dives by avg gap (v: by wins gap, by SP top-100
                misses), the top 3 kept and a window that follows the selection
                below them; rows click like the ribbon, the wheel over it steps
                in its order (as [ / ] do). d swaps the histograms for the dive table
                (the throughput beside it on a wide screen).
  log           3 lines of the wrapper log minus the per-sweep chatter
                (sweep cache / dedup lines); l: large, hidden.
  burn-down     dives remaining against time, finished and projected, and the
                drift of the predicted end: in the focus view only.
  machine       folded into the end of the attention line (load, memory, disk)
                when normal and it fits; chips when not.
  focus view    one dive: a large chart (finished dives; it has priority: on a
                short screen the details shrink to their key rows), state, start and
                duration, the command (cropped), cache hits, sims/s, replay,
                warnings, its traceback if it failed, the milestone timeline with the time each stage took
                (HTML writes folded into one row), pages written, log lines; a
                burn-down when rows are left. >= 170 columns, a finished dive: a
                gameplay column beside the details (identity card, SP gap, gained
                / lost matchups), cropped to the details' height. Recent exceptions (failures,
                warnings, sleep gaps) are listed in the help overlay.

Stat-product (SP) gap, per finished dive, from its chart summary, PRIMARY moveset (index 0)
only: avg gap = the best average battle score minus SP rank 1's; wins gap = the most matchups
won minus SP rank 1's (the charts' definitions, below); SP top-100 overlap = of the 100
spreads at SP rank <= 100, how many average at or above the 100th-best average (100: SP's top
holds all the best averages; a moveset under 200 spreads: '-'); SP fit = Spearman's rank
correlation of SP rank with the average battle score over every spread (tied averages share their
mean rank; 1.00: SP order is the score order; under 200 spreads: '-'). In the details column, the
dive table (avg+ / won+), the hover caption and --browse (avg+ / won+ / fit), and as LED brightness
(v; misses = 100 - overlap; fit: 1 - fit, the board lowest fit first). No summary yet: '-' (LED: a light shade, '?' in --ascii), never 0. A
star after a figure (board, tables): a later moveset gaps more (avg by >= 1.0, wins by >= 3); click
it for that dive on that moveset. The identity card (>= 150 columns,
colour) adds every moveset's gap, clickable: the chart moves to that moveset.

Browse mode (--browse): no chain log needed. Lists the newest replay blob per (species,
league, shadow) under userdata/replay (file-name rules: the comment above BLOB_NAME), Great and
Ultra only (ML guides write no blob). Print once: the whole table sorted by avg gap (--select
adds that dive's chart; --chart builds its summary). --watch: [table | the selected dive's
chart], summaries built in the background as in the bake view; keys arrows / j k, c, m M, s
(avg gap, wins gap, SP fit, species), enter, o, x, w, ?, q.

Time buckets ("where its time went"): screening, mirror slayer + P2 1 (the
mirror pass, which is moveset 1's Phase 2), Phase 2 2..N, scenario sweeps, L51
pass, population, HTML, other, from log timestamps.

ETA model (one for every panel): each waiting dive's prediction is its time in
the last COLD bake (older chain logs, warm re-renders skipped) x this bake's
ratio sum(actual) / sum(old) over the finished, not-slept dives that have an
old time (unscaled, and said so, until 2 can calibrate it; a league with dives
of its own uses its own ratio shrunk toward the pooled one, (n x own + k x pooled)
/ (n + k) with k = 5 while n < 5, then 25 / n, and 0 from n = 10 (k_eff), so its first dives nudge
the ETA rather than switch it and a league with 10 dives runs at its own pace; a league with
none is labelled "extrapolated"); a dive with no old time, or whose old run slept (a clock jump
or a log gap over 15 min), takes this bake's league mean (or the other league's
mean x the ratio of league medians in the newest COLD chain). ETA = the live
dive's remainder + the waiting dives + the tail steps from the last SUCCESS
chain; the Master step counts only once 3 guides have finished in this bake (n
left x the mean of the finished guides' own times, from their "timing:" lines,
less the running guide's progress; their sweep-cache hits shown as a running rate),
until then the ETA says it EXCLUDES it (with a past run's "ML timing:" figure and
its hit rate when a log has one, so a warm figure reads as warm). A bake whose own sweep-cache hit ratio
is over 50 % is flagged WARM (its speed-up is mostly cache, not engine).

Short or narrow screens compact in this order (LEVELS): the log first, then the
hints (legend, footer keys), the throughput details, then the throughput and vs
last, the screening column, the now panel and chain steps shrink, the
histograms shrink then go, finished league rows fold to a one-line meter, the
chain steps go, then the now panel, and the selected-dive chart LAST (20 -> 16
-> 13 -> 8 rows). Lines left over at the chosen level grow the histograms and
the chart (a text-only selected block's go to the histograms), then the footer
keys (--watch) and the log in its large mode. If even the last level is too tall the page is cut from the bottom (the
header always stays).

Charts: a replay blob unpickles to ~2 GB, so the dashboard never loads one. A helper
process (this script with a hidden --_summarize flag, os.nice 10) reduces one blob to a
.npz in ~/.cache/gopvpsim/dashboard/ (~90-150 KB in the older v2 format, ~55-235 KB in v3,
which adds every spread's IVs and the highlights' per-matchup scores; keyed by the blob's name; a summary made
from another mtime / size of the blob is stale), one helper at a time (across dashboards:
an flock on helper.lock in that dir; temp files of a killed helper are swept). --watch runs it for
the selected dive first, else pre-computes the finished dives newest first (paused while
memory_pressure reports under 15 % free); until a summary exists the slot says "loading
chart...". Print-once / --html show what is cached; --chart builds the selected dive's.
No helper starts on a blob modified in the last BLOB_SETTLE_S (still being written); a blob
that changes while its helper runs is re-queued, not failed; a helper that fails is retried
once after HELPER_RETRY_S, then remembered for that version of the blob (retried when it
changes); a summary in another format (a helper launched from the script as edited on disk
since the dashboard started) says "restart the dashboard";
an unwritable cache stops the helpers (checked before a blob is loaded); an unreadable
summary is rebuilt. Older-format (v2) summaries are drawn as they are and rebuilt as v3 in the
background after the missing ones (same queue, same memory pause), so + and the popup's lists
work for every dive without a key. The comparison popup for a spread that is not one of the
three highlights says "comparing..." while the same queue runs a second hidden helper
(--_spread BLOB --_mi K --_idx I[,J]) that writes just those spreads' per-matchup scores to
~/.cache/gopvpsim/dashboard/spreads/ (a few KB each, cached like the summaries); it runs ahead of
the pre-compute and through the memory pause (the owner asked for it), and a failure is said in
the popup.
The definitions (opponent IV mode, the win rule, the SP rank tiebreak) are the page's:
see the comment above CHART_CACHE. Not drawn: the page's builds / regions overlay,
anchor IVs, spec-card spreads, the L51 toggle, opponent filter and hover.

Identity, types, motion (pass B):
  - Details: the selected dive's sprite as half-block pixel art (Pillow, from the sprite cache
    ~/Documents/gopvpsim_cache/sprites/<slug>.png, the slug rule of gopvpsim.data._sprite_sources;
    never downloaded; a missing one is a placeholder in the type colour; shadow tinted purple,
    mega / shadow chips). Not in --ascii / --mono or under 150 columns. --watch decodes after the
    frame (never on the event path); decoded rows are cached per (file, mtime, size, slot).
  - Type chips and move colours from the gamemaster on disk (read once; a missing file = no colour).
  - Big ETA: 3-row digits at the header's right on screens >= 70 rows (the rows come from the
    histograms, never the chart).
  - Finish: a SUCCESS / FAILED banner (totals, pace vs the last cold bake with its n, slowest
    dives; the failure and the last log lines) - over the screen in --watch until any key, at the
    top of print-once / --html. Stretched over >= 14 spare rows (>= 150 columns): the run time in
    big digits and three columns (by league, slowest, SP-gap leaders). --watch posts one macOS notification on the transition
    (--no-notify; --bell also rings).
  - Motion (--watch only): LED ripple + fade-in for a newly finished dive, chart draw-in (300 ms,
    skipped while moving fast), progress shimmer, click flash, selection glide, the finish sweep.
    Off: the a key, --no-anim, BAKE_DASHBOARD_NO_ANIM=1; never in ascii / mono / print-once.
  - + : a finished dive's gained / lost matchups (best avg or most won vs SP rank 1; summary v3).

Data sources (read-only; the only files written are the --html page, the marks files under
userdata/dashboard/, and the cache dir above: chart summaries, plus history/<log>.json, each old chain log's scan keyed on its
size and mtime, so a fresh process (--oneline) does not rescan the September logs):
  userdata/logs/overnight_status.txt            the chain's one-line status
  userdata/logs/20??-??/overnight_*.log         the tee'd wrapper log (newest by
                                                filename stamp), parsed
                                                incrementally (cached by offset)
  older overnight_*.log                         history: tail-step durations of
                                                the last SUCCESS chain, the
                                                Ultra/Great duration ratio, and
                                                per-slug last cold-bake times
  opponent_pools/master_top60.txt               the ML step's species (count)
  ~/Documents/gopvpsim_cache/*.json             data-cache age (oldest mtime)
  userdata/replay/*.replay.pkl.gz               chart summaries (by the helper process only)
  pmset -g batt, ioreg (lid), memory_pressure,  machine probes, rate-limited,
  os.getloadavg, ps (the bake's memory),        each failure = "unknown", never
  shutil.disk_usage, pgrep (ps / pgrep are      "dead"
  often blocked by the sandbox: then liveness
  comes from the log's last-write age alone)

Liveness: the chain is judged by the wrapper log's last-write age, not by ps:
inside a running dive (a line every few seconds) quiet for 7.5 min is a yellow
chip and 12.5 min is stalled (red; the longest current-engine silence is 145 s,
in an Ultra dive: DIVE_QUIET_S); between dives and in the tail steps stalled
after 10 min; presumed NOT RUNNING after 30 min. A log mtime in the future is
flagged as clock skew and judged by its newest timestamp instead. The status
file's FAIL / FATAL is believed only for the newest log and only if it falls
inside that chain (start .. last line + 6 h); otherwise it is shown as a
yellow chip. No log at all is a red chip, never an all-clear.
tests/test_bake_dashboard.py renders a fake bake at several sizes.

Modules (scripts/bake_dashboard_lib/; scripts/bake_dashboard.py is the command). A name another
module owns is always read as module.name, never imported by name, so a rebind (the glyph set,
a test's monkeypatch) reaches every caller. Listed in import order: a module uses at import
time only modules above it.
  config      Paths and thresholds of the bake dashboard: no logic, imported by everything.
  textfmt     Plain-text formatting: durations, rates, slugs, a padded markdown table. No Rich, no colour.
  keymap      The key table (KEYS) the footer, the help overlay and the dispatch tests are built from.
  input       Terminal input: key and mouse report parsing (SGR / X10), click detection, raw reads.
  logparse    Reading the bake: the wrapper-log parser (LogParser), the status file, older chain logs.
  machine     Machine probes (power, lid, memory, disk, the bake's processes); a failed probe reads as None.
  theme       Palette, glyph sets (configure: Unicode / --ascii) and colour arithmetic. Glyph names are rebound by
              configure(), so other modules read them as theme.NAME.
  motion      Animation state: running effects (fx), easing, the LED and chart draw-in styles.
  hitmap      Hit targets: styles that carry what a screen cell is (hot / tag), the map read off a rendered frame,
              and the per-frame state the event handlers read (_FRAME).
  widgets     Small renderables every panel uses: badges, chips, keycaps, meters, sparklines, the braille canvas,
              block digits, section rules, text fitting.
  frames      Renderables that join panels: side by side with fused borders (Fused), stacked (VStack), cropped.
  snapshot    collect(): everything the screen shows, as one dict, and the figures derived from it (chain state,
              the ETA model, throughput, alerts).
  uistate     UI: the immutable state of the live screen, and the selection helpers that read it.
  pokedata    The gamemaster on disk, species and move types, the dive registry, sprites.
  summary     Replay-blob summaries: what the chart helper process writes, the cache, the helper job queue.
  spgap       The stat-product gap of a dive: how far the best spreads are from SP rank 1 (numbers only).
  sitepages   A dive's page on the local site: its slug, its path, whether it exists.
  ordering    The dive table's order (s) and what browse mode shows.
  finder      The "/" search: what it matches and which LEDs it lights.
  plots       The scatter chart of a dive (avg score / matchups won against SP rank), its legend, key and title.
  compare     One spread against SP rank 1: gained / lost matchups (+) and the comparison popup (p).
  ledstrip    The LED strip: one cell per dive, the neighbour ribbon, the legend, the caption.
  panels      The page's panels: header, footer, the live dive, chain steps, throughput, the log, vs the last bake.
  gapviews    The SP gap on screen: the details card, the gap board, table cells and tints.
  details     The selected-dive block: details column, identity card, chart slot, Master guide cells.
  divetable   The dive table (d).
  histograms  Dive duration per league as histograms, and the burn-down chart.
  focusview   The focus view (Enter): everything about one dive.
  help        The help overlay.
  finish      The finish banner over the screen when the chain ends.
  actions     Side effects a key asks for: write the marks file, open a page, notify.
  layout      The page: which blocks fit a console (compaction levels), the cross-frame block cache, frame().
  browser     --browse: the replay blobs as a table with the selected dive's chart.
  dispatch    Events to UI state: handle_event (keys, mouse against the hit map). Pure; side effects are actions.
  app         The live loop (watch), idle prefetch / prewarm, and the command line (main).
"""
import copy

from . import (  # noqa: F401  (import-time order)
    config, textfmt, keymap, input, logparse, machine, theme, motion,
    hitmap, widgets, frames, snapshot, uistate, pokedata, summary, spgap,
    sitepages, ordering, finder, plots, compare, ledstrip, panels, gapviews,
    details, divetable, histograms, focusview, help, finish, actions, layout,
    browser, dispatch, app,
)

# Every in-memory cache and piece of live state, by the module that owns it: what differs between a
# fresh process and one that has drawn frames. reset_state() puts each back to its import-time value
# IN PLACE (the tests' isolation; a new cache belongs here, and a test checks none is missing).
STATE = (
    (logparse, "_PARSERS"), (logparse, "_HISTORY"), (machine, "_PROBES"), (motion, "ANIM"), (motion, "_FX"),
    (hitmap, "_FRAME"), (hitmap, "_META"), (hitmap, "_HOT"), (hitmap, "_PERF"), (hitmap, "_GEN"),
    (input, "_TAIL"), (snapshot, "_DRIFT"),
    (pokedata, "_GM"), (pokedata, "_REG"), (pokedata, "_SPR"), (pokedata, "_SPR_FILE"), (pokedata, "_SPR_TODO"),
    (pokedata, "SPRITE_LAZY"), (pokedata, "SPR_LAST"),
    (summary, "_SUMS"), (summary, "_JOBS"), (summary, "_STAT"), (summary, "_SPREADS"),
    (spgap, "_GAPS"), (spgap, "_BMEMO"),
    (details, "_OLDER"), (details, "_MSGAPS"), (details, "SCREEN"), (divetable, "_TABLE_WIN"), (focusview, "_FOCUS_R"),
    (finish, "_FIN"), (actions, "_OPENED"),
    (layout, "_LAYOUT"), (layout, "_MEMO"), (layout, "_XC"), (layout, "_FOCUS_SHED"),
)
_INITIAL = [copy.deepcopy(getattr(m, n)) for m, n in STATE]


def reset_state():
    """Every cache and live-state container of STATE back to its import-time value, in place."""
    for (m, n), v in zip(STATE, _INITIAL):
        cur, v = getattr(m, n), copy.deepcopy(v)
        if cur is None or type(cur) is not type(v):          # (rebound to something else: replaced)
            setattr(m, n, v)
        elif isinstance(cur, dict):
            cur.clear()
            cur.update(v)
        else:                                                # list, deque
            cur.clear()
            cur.extend(v)
