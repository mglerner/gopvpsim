#!/usr/bin/env bash
# Overnight re-dive + article regen + comparison + verify pipeline.
#
# Runs all website dives serially (the focal list is
# run_website_dives.DIVES, DERIVED from the opponent pools since
# 2026-09-10 -- 136 dives when counted 2026-09-25; see
# run_website_dives.DIVES for the live list, not any literal here),
# patches per-opponent anchors, renders the Aegislash form-change comparison
# page + first-draft narrative article and the Forretress/Jumpluff/Ninetales
# comparison pages, bakes the Master-league ML IV guides (run_iv_guides.py,
# whole master_top60 pool), rebuilds the Great League matchup web, rebuilds
# the site index, and runs the link verifier.
#
# 2026-06-25 changes: the Oinkologne CD article + Male-vs-Female comparison
# steps were removed (both pages archived/deleted from the site -- see
# TODO.md); the ML IV-guide bake was added as a tail step. (The old "~7h
# cold" estimate predates the cache-rework. Measured with the sweep cache on:
# 3.9 min on 2026-09-12, 194 s in the 2026-09-20 chain. A cold ML tail on the
# current engine has NOT been measured.)
# Concurrency (2026-06-27): dives run all-cores serially (--reserve-cpus 0);
# ML guides run ONE-AT-A-TIME, each fanning across all cores (--jobs 1) --
# since the cache-rework one guide already saturates the cores, so the old
# --reserve 0 / N-concurrent-guides model oversubscribed. See run_iv_guides.py.
#
# Usage:
#   nohup scripts/overnight_redive.sh &
#
# Produces:
#   userdata/logs/2026-04/overnight_YYYYMMDD_HHMMSS.log  (full output)
#   userdata/logs/overnight_status.txt                   (single status line)
#
# Morning check: `python scripts/verify_overnight.py` — one-shot
# aggregate of chain status, dive-dir freshness (stale split-orphan
# detection), opponent-pool sanity markers, and all four ship gates
# (run_ship_gates.SHIP_GATES).
# (`tail userdata/logs/overnight_status.txt` is the raw pass/fail line;
# scan the log file for per-step elapsed times.)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

export PYTHONUNBUFFERED=1

TS="$(date +%Y%m%d_%H%M%S)"
# Derive the month dir from the clock, not a literal. The old hardcoded
# "2026-04" sent every later chain's log into an April directory (the
# 2026-07-06 bake's log landed there), which also mis-sorts
# verify_overnight.py's newest_chain_log() -- it globs */overnight_*.log
# and sorts by path, so a July log filed under 2026-04/ ranks below a
# May log filed correctly.
LOG_DIR="userdata/logs/$(date +%Y-%m)"
mkdir -p "$LOG_DIR"
LOG="${LOG_DIR}/overnight_${TS}.log"
STATUS="userdata/logs/overnight_status.txt"

echo "overnight chain PID $$ starting at $(date)" > "$STATUS"

# Keep the machine awake for the whole chain -- for the cases software can
# control. The 2026-08-06 bake lost 18h to a mid-run sleep (dives paused
# Aug 7 16:48 -> Aug 8 10:54, only DarkWake slivers ran), which pushed the
# run past the pinned data-cache TTL and produced a mixed-gamemaster bake
# (recovered: the vintage delta happened to be purely additive, verified
# via migrate_cache -- but that was luck). caffeinate -is prevents idle
# and timer/battery system sleep for this script's lifetime (assertion
# dies with the PID). It CANNOT prevent lid-close clamshell sleep -- no
# process can, absent an external display -- so "leave the lid open" is a
# pre-launch trigger on docs/predive_checklist.md, not a software fix.
caffeinate -is -w $$ &

# Keep the data-cache TTL fresh for the WHOLE run (touch-at-launch added
# 2026-09-10; made periodic the same day). CACHE_TTL is 24h. A launch-only
# touch was sized for a ~13.5h bake, but the 2026-09-10 Twilight Trails run
# projected ~46h -- nearly two full TTL windows -- so a single touch is not
# enough and "remember to re-touch tomorrow" is exactly the step that gets
# missed overnight. That miss is what produced the 2026-08-06 mixed-gamemaster
# bake (recovered by luck: the vintage delta happened to be purely additive).
#
# NB this only moves the mtime -- it does not refetch, so the pinned content is
# unchanged, and userdata/_preserved/gamemaster_vintages/ holds the blob this
# bake runs against if a mixed-vintage recovery is ever needed.
CACHE_DIR_PATH="$HOME/Documents/gopvpsim_cache"
# Pin the data cache for the whole chain (2026-09-20): gopvpsim.data serves
# an existing cache file whatever its age while this is set, so a closed lid
# -- clamshell sleep, during which the age-based keeper below cannot tick --
# can no longer let a file cross CACHE_TTL and refetch mid-bake. The keeper
# stays as belt-and-braces for tools that read the files without data.py.
export GOPVPSIM_PIN_DATA_CACHE=1
CACHE_TOUCH_POLL="${CACHE_TOUCH_POLL:-60}"           # re-check every minute
CACHE_TOUCH_MAX_AGE="${CACHE_TOUCH_MAX_AGE:-21600}"  # touch once older than 6h

touch_data_cache() { touch "$CACHE_DIR_PATH/"*.json 2>/dev/null || true; }

# Age of the OLDEST cache file in seconds (0 if the dir is empty). Oldest, not
# newest, because data.py checks each file independently -- one lagging file is
# enough to trigger a refetch.
cache_age_secs() {
    local now oldest m
    now=$(date +%s)
    oldest=$now
    for f in "$CACHE_DIR_PATH"/*.json; do
        if [ -e "$f" ]; then
            m=$(stat -f %m "$f" 2>/dev/null) || continue
            if [ "$m" -lt "$oldest" ]; then oldest=$m; fi
        fi
    done
    echo $(( now - oldest ))
}

touch_data_cache

# Sleep tripwire (2026-09-25). The keeper below cannot tick while the machine
# is asleep, so when the wall clock moves much more than one poll between two
# ticks, the excess is (roughly) system sleep. Write a WARN line into
# the chain log so a paused bake is visible where its timings are read: the
# 2026-09-20 bake lost 1.82 h to two lid-closes that were first misread as
# slow render code, and the 2026-08-06 bake lost 18 h the same way.
# verify_overnight.py's pmset check is the authoritative count; this is the
# in-log breadcrumb. Defined before the fork (log() below is not).
CLOCK_JUMP_SLACK="${CLOCK_JUMP_SLACK:-120}"   # seconds of lateness tolerated
clock_jump_warning() {
    local gap=$(( $2 - $1 ))
    if [ "$gap" -gt $(( CACHE_TOUCH_POLL + CLOCK_JUMP_SLACK )) ]; then
        printf '%s [WARN] wall clock jumped %ss between %ss keeper ticks (~%ss unaccounted): system sleep? see pmset -g log\n' \
            "$(date '+%Y-%m-%d %H:%M:%S')" "$gap" "$CACHE_TOUCH_POLL" \
            "$(( gap - CACHE_TOUCH_POLL ))"
    fi
}

# AGE-BASED, not interval-based (tightened 2026-09-10). data.py computes
# staleness as `time.time() - mtime` -- WALL CLOCK, which keeps advancing while
# the machine is asleep. A plain `sleep N` timer may not advance across system
# sleep, so an interval-based refresher can stay frozen while the cache ages
# past the TTL underneath it. Re-reading the real age on a short poll removes
# that dependency: however long the machine was out, the first wakeup after it
# sees the true age and touches immediately.
#
# `$$` is this script's PID even when read inside `( )`, so `kill -0 $$` is a
# liveness check on the chain: the loop self-terminates within one poll if the
# chain dies, and the EXIT trap kills it promptly on a normal finish. Forked
# BEFORE the trap is installed, so the subshell does not inherit it.
(
    last_tick=$(date +%s)
    while kill -0 $$ 2>/dev/null; do
        sleep "$CACHE_TOUCH_POLL"
        kill -0 $$ 2>/dev/null || break
        now_tick=$(date +%s)
        # `|| true`: a failed log write must not kill the TTL keeper (set -e).
        clock_jump_warning "$last_tick" "$now_tick" >> "$LOG" || true
        last_tick=$now_tick
        if [ "$(cache_age_secs)" -gt "$CACHE_TOUCH_MAX_AGE" ]; then
            touch_data_cache
        fi
    done
) &
CACHE_TOUCH_PID=$!
trap 'kill "$CACHE_TOUCH_PID" 2>/dev/null || true' EXIT

log() {
    printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" | tee -a "$LOG"
}

status() {
    printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" > "$STATUS"
}

step() {
    local label="$1"
    shift
    log "[STEP] $label"
    status "[STEP] $label"
    local t0=$(date +%s)
    # `|| rc=$?` keeps a failing step from tripping `set -e` inside this
    # function — without it, bash exits HERE and (because ERR traps are
    # not inherited by functions absent `set -E`) neither the [FAIL]
    # branch below nor the FATAL trap ever writes a terminal status.
    # That silent-death mode misattributed the 2026-06-11 Aegislash
    # (Blade) dive crash to a laptop sleep, twice.
    local rc=0
    "$@" 2>&1 | tee -a "$LOG" || rc=$?
    local elapsed=$(( $(date +%s) - t0 ))
    if [[ $rc -ne 0 ]]; then
        log "[FAIL] $label (rc=$rc, ${elapsed}s)"
        status "[FAIL] $label after ${elapsed}s"
        exit 1
    fi
    log "[DONE] $label (${elapsed}s)"
}

# -E so the ERR trap also fires for failures inside functions (it is
# not inherited by them otherwise).
set -E
trap 'rc=$?; log "[FATAL] overnight chain aborted (rc=$rc) at line $LINENO"; status "[FATAL] aborted (rc=$rc)"; exit $rc' ERR

log "=== overnight chain start ==="
log "log: $LOG"
log "status: $STATUS"
log ""
log "Status box (paste into another terminal pane):"
log "  watch -n 5 -c 'scripts/chain_status.py --chain overnight'              # needs: brew install watch"
log "  while true; do clear; scripts/chain_status.py --chain overnight; sleep 5; done   # no deps"
log ""

# 1. All website dives (serial, per run_website_dives.DIVES). Aegislash GL
#    rejoined the chain 2026-04-21 so the 2026-04-21 rename refactor
#    (drop compound <br> tier names, auto-gen standalone-mode narrative
#    for non-CD species) reaches every shipped dive.
# Reserve count is env-overridable: default 0 (unattended overnight = all
# cores). Set DIVE_RESERVE_CPUS=1 for an attended run that leaves a core free
# (e.g. `DIVE_RESERVE_CPUS=1 scripts/overnight_redive.sh`). Only the dive step
# is affected; the ML guides (step 7b) still fan across all cores per guide.
step "Running website dives via run_website_dives.py" \
    python scripts/run_website_dives.py --reserve-cpus "${DIVE_RESERVE_CPUS:-0}"

# The retrofit-only patch_dive_*.py patchers were deleted in the S7
# cleanup (2026-06-12): everything they carried is baked into the
# renderer + engine.js, and a successful Step 1 re-dive produces fresh
# HTMLs natively. patch_dive_species_narrative.py (run inside
# run_website_dives.py) is the only surviving patcher.

# (Steps 2 & 3 -- the Oinkologne CD article and Male-vs-Female comparison --
#  were removed 2026-06-25. The male Oinkologne dive is no longer in DIVES, so
#  both pages would have shipped stale male data; both are archived/deleted
#  from the site. See TODO.md.)

# 4. Aegislash Blade-vs-Shield comparison page (GL only).
# UL dropped 2026-05-17 per HSH Discord review (S2): not competitively
# viable, dropped from the site.
step "Rendering Aegislash Blade-vs-Shield GL comparison" \
    python scripts/compare_loadouts.py comparisons/aegislash-blade-vs-shield.toml

# 5 / 5a. The Forretress fast-move x shadow and Jumpluff regular-vs-Shadow
#    comparisons were REMOVED 2026-09-12. Both read from dive dirs the
#    Twilight Trails dive-list rebuild retired
#    (forretress-shadow-volt-switch-great-league, shadow-jumpluff-great-
#    league), so compare_loadouts.py raised FileNotFoundError -- "No dive
#    HTML in <dir> matches loadout". Michael's call: fine not to carry them
#    as standard. The TOMLs are kept in comparisons/ and still run by hand
#    if those dives are ever re-added; see comparisons/RETIRED.md.

# 5b. Kanto Ninetales regular-vs-Shadow comparison (added 2026-06-03).
#     Reads from the ninetales-great-league and shadow-ninetales-great-
#     league dive dirs the chain produced in step 1.
step "Rendering Kanto Ninetales regular-vs-Shadow comparison" \
    python scripts/compare_loadouts.py comparisons/ninetales-regular-vs-shadow.toml

# 6. (REMOVED 2026-06-25) Aegislash GL first-draft narrative article.
#    write_aegislash_narrative.py emits an AI-drafted page via its OWN
#    bespoke minimal HTML template (not generate_article.py), so it
#    shipped white/chrome-less and was never expert-reviewed. The page is
#    deleted from the site; if an Aegislash form-change article is ever
#    wanted, route it through generate_article.py with an expert TOML like
#    every other article. UL was already dropped 2026-05-17 (an HSH Discord member S2).
# step "Generating Aegislash GL first-draft article" \
#     python scripts/write_aegislash_narrative.py great

# 7. Great League matchup web (cross-species all-pairs matrix). Standalone
#    page with its own pool sim (~9s), not derived from the dives, but
#    rebuilt here so the published matrix carries the current engine's
#    scores. Added 2026-06-15 after it was found stale at a pre-shadow-CMP
#    vintage because it had been missing from this chain.
step "Building Great League matchup web" \
    python scripts/build_matchup_web.py

# 6b. Ultra League matchup web. Added 2026-09-10. build_matchup_web.py RE-SIMS
#     from a pool file at PvPoke default IVs and consumes no dive output, so
#     this is independent of the dives above -- it is sequenced here only to
#     keep the site's pages built in one place.
step "Building Ultra League matchup web" \
    python scripts/build_matchup_web.py --league ultra \
        --pool opponent_pools/ul_top60.txt \
        --out userdata/website/matchups-ultra/index.html

# 6c. Meta Explorer (userdata/website/meta/). Two commands in one step:
#     meta_export.py re-exports every dive's newest replay blob into
#     userdata/meta_export (--verify checks each file against its blob; it
#     re-exports all dives each run, about an hour), then
#     build_meta_report_page.py writes the page and copies the export files
#     next to it. Runs after the dives because it reads their blobs.
#     --since TS (this chain's start): only blobs this bake wrote. Without
#     it --all also picks up old blobs of dives no longer on the site, which
#     carry no bake stamp and fail the step (17 of them on the first run).
#     Added with the Meta Explorer's first publish.
step "Building Meta Explorer" \
    bash -c "python scripts/meta_export.py --all --since $TS --verify && python scripts/build_meta_report_page.py --out userdata/website/meta --data-dir userdata/meta_export"

# 7b. Master-league ML IV guides (run_iv_guides.py, whole master_top60 pool).
#     Independent COLD job (the float32 engine fix + fresh PvPoke pull orphaned
#     the caches), sequenced AFTER the dives so the two never oversubscribe the
#     cores. --jobs 1: SERIAL guides, each fanning across all cores via iv_sweep
#     -- the GL/UL pattern. (Post-cache-rework one guide already saturates all
#     cores, so the old --reserve 0 / N-concurrent-guides model oversubscribed
#     ~Nx; see run_iv_guides.py docstring.) --no-index-refresh: the chain's own
#     index rebuild (Step 8, next) owns index.html, so the per-guide rebuilds
#     don't race it.
#
#     Run OUTSIDE step() ON PURPOSE: run_iv_guides.py exits 1 if ANY single
#     guide fails (sys.exit at its tail), which through step()'s FATAL trap
#     would abort the final index+verify steps and lose the new Reshiram (Shadow)
#     guide from the index. A single bad guide must not kill the rest, so this
#     block only WARNs on a non-zero rc and lets the chain continue.
log "[STEP] ML IV guides (run_iv_guides.py, master_top60, serial / all cores each)"
status "[STEP] ML IV guides"
ml_t0=$(date +%s)
ml_rc=0
python scripts/run_iv_guides.py --no-index-refresh --jobs 1 2>&1 | tee -a "$LOG" || ml_rc=$?
ml_elapsed=$(( $(date +%s) - ml_t0 ))
if [[ $ml_rc -ne 0 ]]; then
    log "[WARN] ML IV guides reported failures (rc=$ml_rc, ${ml_elapsed}s) -- continuing to index+verify; grep the log for 'FAILED' lines"
    status "[WARN] ML guides had failures after ${ml_elapsed}s"
else
    log "[DONE] ML IV guides (${ml_elapsed}s)"
fi

# 7c. Build the Reader's Guides (guides/ -> userdata/website/guides/). Dive
#     pages hardcode ~5 links each into these; without this step a fresh
#     machine has no guides/ dir and every dive page dangles those links
#     (1580 link-verify errors on the 2026-07-06 fresh-laptop bake). Runs after
#     the dives so its {{dive:...}} reference tokens resolve, before index +
#     link-verify.
step "Building Reader's Guides" \
    python scripts/build_guides.py

# 7d + 8. Cramorant certification, then the site index, as ONE step.
#     Certification (docs/cramorant_policy_plan.md "Post-bake certification
#     runbook"): every bake re-renders the Cramorant pages, and
#     publish_website.sh refuses a page whose bytes differ from the record,
#     so a chain that skips this leaves the publish gate red (2026-12-07).
#     First check the US artifacts (PLAN2 C5): every rendered page needs a
#     finished stride-1 artifact on its fingerprint, made before the bake
#     (cramorant_certify.py --simulate-us --stride 1); without one this
#     fails in seconds, printing the command, before the certifier can
#     overwrite the record. Then certify at full resolution, re-render the
#     strategy article (it refuses without a clean record or with an empty
#     owner slot), run the publish gate's own check, then rebuild the index
#     so the new pages show up in the top-level link page.
#     One step, and the label still starts "Rebuilding website index", because
#     the bake dashboard keys its step list on these labels and its layout is
#     tuned to the current number of steps.
#     The strategy page rides this step too: its six top-250 grids are
#     re-run on the bake's engine and rankings (about 15 s each), then the
#     site copy is rendered with its example links verified on PvPoke
#     (render_strat_page.py --site refuses an empty passage or a stale grid).
step "Rebuilding website index (after the Cramorant certification)" \
    bash -c "python scripts/cramorant_certify.py --check-artifact && python scripts/cramorant_certify.py --league both --selftest 5 --out userdata/certify/cramorant_record.json && python scripts/render_pogodives_strategy_article.py && python scripts/cramorant_certify.py --check-record userdata/certify/cramorant_record.json && python scripts/strat_grid.py --restart --workers 6 && python scripts/render_strat_page.py --site && python scripts/build_website_index.py"

# 9. Final ship-gate sweep -- ALL gates from the shared roster
#    (run_ship_gates.SHIP_GATES: verify_tests, verify_article_links,
#    verify_no_unicode_dashes, verify_dev_counts).
#    This chain used to run only the link gate and could print SUCCESS
#    with dash violations present (DRY review 2026-08-05 entry 3b).
step "Running ship gates (roster: run_ship_gates.py)" \
    python scripts/run_ship_gates.py

# Surface the ML best-effort tail step in the final status. The chain itself
# completed (dives + index + verify all passed), so this stays a SUCCESS line,
# but a partial/failed ML bake must be visible to a human glancing at
# overnight_status.txt -- and verify_overnight.py check [5] is the authoritative
# gate that goes red on it.
if [[ ${ml_rc:-0} -ne 0 ]]; then
    log "=== overnight chain SUCCESS (dives OK; ML guides had FAILURES -- run verify_overnight.py) ==="
    status "SUCCESS overnight chain complete -- WARNING ML guides FAILED (run verify_overnight.py)"
else
    log "=== overnight chain SUCCESS ==="
    status "SUCCESS overnight chain complete"
fi
