"""Paths and thresholds of the bake dashboard: no logic, imported by everything."""
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parent.parent      # scripts/
ROOT = SCRIPTS.parent
ENTRY = SCRIPTS / "bake_dashboard.py"                 # the command line; the helper processes run it
CACHE_DIR = Path.home() / "Documents" / "gopvpsim_cache"
STALL_S = 600          # log silent this long between dives / in a tail step: stalled (red)
DEAD_S = 1800          # this long and unfinished: presumed not running (red)
# Inside a running dive the log is written every few seconds. Longest gap between consecutive
# [HH:MM:SS] lines from a dive's banner to its "Done in", measured 2026-12-05:
#   live cold bake overnight_20261205_144334 (Great dives to 16:50, 12,015 gaps): max 58 s (the
#     mirror-population sweep, shadow-malamar-great-league), next 40 s; the first 17 dives: p99.9 28 s
#   09-26 warm chain, the dives without a sleep warning (169,454 gaps): max 57 s (HTML prep)
#   09-10 short chain (4,279 gaps): max 23 s
#   09-10 / 09-20 full chains: 15-35 min silences (1063 s, 2134 s) from the OLD engine's render and
#   Phase 2 progress lines; that engine is gone, so they do not set the bar.
#   re-measured on the same bake at 66 Great dives (17:44): still max 58 s (shadow-malamar), then 52 s
#     (malamar), 40 s; no Ultra dive had run yet.
#   re-measured INCLUDING the Ultra block, at 80/148 (18:50; 11 Ultra dives finished): max 145 s in
#     shadow-snorlax-ultra-league (log lines 30474 -> 30475, [18:17:55] signature dedup ->
#     [18:20:20] "941,031 sims in 0.0s"), then the Great 58 s / 52 s; the other Ultra dives 50 s and
#     under. So Ultra sets the bar, at 2.5x the Great worst.
# So yellow at ~3x and red at ~5x the worst current-engine gap (145 s): 450 s / 750 s (the old
# 180 s / 300 s left the yellow line 1.24x above shadow-snorlax-ultra's silence, a false "quiet"
# waiting for a heavier Ultra dive). Between dives and in the tail steps STALL_S still applies (the
# ship gates' verify_tests prints nothing for ~5 min).
DIVE_QUIET_S = 450     # yellow: a running dive's log quiet this long
DIVE_STALL_S = 750     # red: stalled
STAMP_SLACK_S = 30     # a dive's stamped duration this close to its "Done in X min": the stamps are used
SEED_MIN_N = 2         # finished dives with a last-cold-bake time before the speed ratio is applied
LEAGUE_K = 5           # pseudo-dives of the pooled ratio a league's own ratio is shrunk toward (predictor), while
                       # the league has < LEAGUE_K dives of its own; then k_eff = LEAGUE_K**2 / n; none from n >= 2 LEAGUE_K
SEED_CLAMP = (0.05, 3.0)   # the ratio's clamp (scripts/overnight_eta.py seed_scale uses the same)
WARM_RATIO = 0.5       # a chain log whose sweep-cache hit ratio is above this is warm (overnight_eta.py)
ML_MIN_N = 3           # ML guides finished in this bake before the Master step is extrapolated
PACE_FLAG = 0.10       # a league's own ratio this far from the shrunk one it is predicted with flags the ETA ("low?")
ML_POOL = "opponent_pools/master_top60.txt"   # run_iv_guides.py's default pool (the chain's ML step)
STATUS_SLACK = 6 * 3600  # a status FAIL this long after the log's last timestamped line is not this log's
GAP_S = 900            # a gap between consecutive log timestamps this long: sleep? (yellow)
CACHE_WARN_H = 20      # data cache older than this (TTL 24 h; the chain's keeper touches it at 6 h)
DISK_MIN_GB = 50
MEM_FREE_MIN = 15      # memory_pressure "free percentage" below this: yellow
PROBE_TTL = 30         # machine probes re-run at most this often (s)

# Chain steps of overnight_redive.sh, in order: (label prefix, short name).
STEPS = [("Running website dives", "dives"),
         ("Rendering Aegislash", "Aegislash comparison"),
         ("Rendering Kanto Ninetales", "Ninetales comparison"),
         ("Building Great League matchup web", "GL matchup web"),
         ("Building Ultra League matchup web", "UL matchup web"),
         ("Building Meta Explorer", "Meta Explorer"),
         ("ML IV guides", "ML IV guides"),
         ("Building Reader's Guides", "Reader's Guides"),
         ("Rebuilding website index", "index rebuild"),
         ("Running ship gates", "ship gates")]
LEAGUES = {"great": "Great", "ultra": "Ultra", "master": "Master"}
CHART_CACHE = Path.home() / ".cache" / "gopvpsim" / "dashboard"
GAMEMASTER = CACHE_DIR / "gamemaster.json"
SPRITE_DIR = CACHE_DIR / "sprites"
SPRITE_STUB_B = 200                                  # run_probes: a cached sprite PNG under this many bytes is a stub
