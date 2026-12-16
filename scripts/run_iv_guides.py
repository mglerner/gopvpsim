#!/usr/bin/env python
"""Batch-generate XehrFelrose-style ML IV guides for a pool of species.

Each guide is one ``iv_envelope_analysis.py --all-shields`` run followed by a fast
``render_iv_envelope_article.py`` call. Since the 2026-06-27 cache-rework the
analysis runs on the shared ``deep_dive.iv_sweep`` engine, which fans a SINGLE
guide across all cores (multiprocessing.Pool, min(cpu_count, chunk count)
workers; the old 16-worker cap is gone) -- just like a GL/UL dive. So the right
pattern now is SERIAL guides, each using all cores (the default), exactly
mirroring run_website_dives.py.

History: pre-cache-rework each guide was single-process (~one core) with no
internal worker pool, so this script ran several at once (physical cores -
--reserve). That model now OVERSUBSCRIBES -- N concurrent guides x ~N workers each
thrash the machine. --jobs/--reserve still exist, but because one guide already
uses every core, any value that yields more than one concurrent guide makes the
concurrency preflight in main() ABORT (jobs x cores > physical cores) unless
--allow-oversubscribe is also passed.

Usage:
  python scripts/run_iv_guides.py                       # whole master_top60 pool (serial)
  python scripts/run_iv_guides.py --species "Metagross" "Kyogre"
  python scripts/run_iv_guides.py --jobs 2              # ABORTs at the preflight (see above)
  python scripts/run_iv_guides.py --skip-existing       # skip already-built guides
"""
import argparse
import os
import pathlib
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANALYSIS = os.path.join(ROOT, 'scripts', 'iv_envelope_analysis.py')
RENDER = os.path.join(ROOT, 'scripts', 'render_iv_envelope_article.py')
INDEX = os.path.join(ROOT, 'scripts', 'build_website_index.py')
DEFAULT_POOL = os.path.join(ROOT, 'opponent_pools', 'master_top60.txt')
PY = sys.executable

# Untradeable mythical / Routes-only mons whose real IRL IV floor is the
# 10/10/10 research/raid-reward minimum, NOT the 12/12/12 lucky-trade floor the
# sweep otherwise assumes. These are swept at floor 10 automatically so a
# legitimately-owned sub-12 spread is evaluable (e.g. an 11/13/11 Marshadow).
# Eternatus is included regardless of its trade status: Michael's call
# (2026-06-27) is that it is rare enough to count as special / one-per-account
# in practice, so the 10/10/10 research floor is the right one. Names must
# match the pool entries verbatim.
FLOOR_10_SPECIES = frozenset({
    'Marshadow',
    'Meloetta (Aria)',
    'Jirachi',
    'Keldeo (Ordinary)',
    'Keldeo (Resolute)',
    'Zygarde (Complete Forme)',
    'Eternatus',
})
DEFAULT_IV_FLOOR = 12

# The play every guide sims on, both seats (PLAN2 A6; owner decision O4:
# the guides follow the strat): 'pogodives' (the strat, one tier, no
# toggle) or 'pvpoke' (pvpoke_dp, the guides before that decision). THE
# switch: the overnight chain runs this script without --policy, so this
# constant sets the chain's guides, and verify_overnight checks every fresh
# guide against it.
GUIDE_POLICY = 'pogodives'


def physical_cores():
    """Physical (not hyperthread) core count, so we don't oversubscribe the
    CPU-bound sims. sysctl on macOS; os.cpu_count() elsewhere as a fallback."""
    if sys.platform == 'darwin':
        try:
            return int(subprocess.check_output(
                ['sysctl', '-n', 'hw.physicalcpu']).strip())
        except Exception:
            pass
    return os.cpu_count() or 2


# Slug formulas are single-sourced in ml_guide_slugs (entry 3d); re-
# exported here because verify_overnight historically reads rig.json_slug.
from ml_guide_slugs import article_slug, json_slug  # noqa: E402, F401


def read_pool(path):
    species = []
    with open(path) as f:
        for line in f:
            line = line.split('#', 1)[0].strip()
            if not line:
                continue
            # Tolerate inline pool overrides ("Species | fast=...") -> just the name.
            species.append(line.split('|', 1)[0].strip())
    return species


def _last_err(proc):
    err = (proc.stderr or '').strip()
    return err.splitlines()[-1] if err else f'exit {proc.returncode}'


_CACHE_HIT_RE = re.compile(r'sweep cache: (\d+)/(\d+) opponent columns hit')


def guide_cache_hits(species, logs_dir=None):
    """(hit, total) sweep-cache columns summed over one guide's log; (0, 0)
    when the log is missing or has no such line.

    For the timing lines below ONLY, so it must never fail a guide: any
    error reads as (0, 0). A guide's seconds mean little without this: the
    same 60 guides took 3.4 min with 47/60 columns cached per sweep, and the
    per-guide logs that say so are deleted at the start of the next run.
    """
    try:
        root = pathlib.Path(logs_dir) if logs_dir else pathlib.Path(
            ROOT, 'userdata', 'logs', 'iv_guides')
        text = (root / f'{json_slug(species)}.log').read_text(errors='replace')
        pairs = [(int(a), int(b)) for a, b in _CACHE_HIT_RE.findall(text)]
        return sum(a for a, _ in pairs), sum(b for _, b in pairs)
    except Exception:
        return 0, 0


def timing_line(species, seconds, hit, total):
    """The per-guide timing line. Additive: the '[n/N] OK ...' line above it
    is parsed by chain_status / iv_guides_status / bake_dashboard and keeps
    its format (whose 0.1-min resolution reads a 3 s guide as 0.0)."""
    cache = f'{hit}/{total} columns hit' if total else 'no cache lines'
    return f'    timing: {species} {seconds:.1f}s, sweep cache {cache}'


def run_one(species, iv_floor=DEFAULT_IV_FLOOR, policy=GUIDE_POLICY):
    json_path = os.path.join(
        'userdata', 'dives', f'{json_slug(species)}_iv_envelope_all9.json')
    t0 = time.time()
    extra_args = [] if iv_floor == DEFAULT_IV_FLOOR else ['--iv-floor', str(iv_floor)]
    if policy != 'pvpoke':
        # iv_envelope_analysis defaults to pvpoke; leaving the flag off keeps
        # the default command line what the watch views parse.
        extra_args += ['--policy', policy]
    # Drop any stale per-guide log so iv_guides_status.py / chain_status.py read
    # only THIS run's phase lines. iv_envelope_analysis's init_logger re-creates
    # the dir/file (it appends, so a leftover log from a prior run would
    # otherwise show an out-of-date "current phase").
    pathlib.Path(ROOT, 'userdata', 'logs', 'iv_guides',
                 f'{json_slug(species)}.log').unlink(missing_ok=True)
    a = subprocess.run([PY, ANALYSIS, '--all-shields', *extra_args, species],
                       cwd=ROOT, capture_output=True, text=True)
    if a.returncode != 0:
        return species, False, f'analysis failed: {_last_err(a)}', time.time() - t0
    r = subprocess.run([PY, RENDER, json_path],
                       cwd=ROOT, capture_output=True, text=True)
    if r.returncode != 0:
        return species, False, f'render failed: {_last_err(r)}', time.time() - t0
    return species, True, f'{article_slug(species)}-ml-iv-guide', time.time() - t0


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--pool', default=DEFAULT_POOL,
                    help='opponent-pool file listing the species (default: master_top60)')
    ap.add_argument('--species', nargs='*',
                    help='explicit species list (overrides --pool)')
    ap.add_argument('--reserve', type=int, default=None,
                    help='LEGACY pre-cache-rework concurrent model: run '
                         '(cores - reserve) guides at once. Off by default; the '
                         'default is now SERIAL (one guide, all cores).')
    ap.add_argument('--jobs', type=int, default=None,
                    help='concurrent guides (default 1: serial, each guide fans '
                         'across all cores via iv_sweep). >1 always '
                         'oversubscribes, so the preflight ABORTs unless '
                         '--allow-oversubscribe is also given.')
    ap.add_argument('--skip-existing', action='store_true',
                    help='skip species whose article dir already exists')
    ap.add_argument('--no-index-refresh', action='store_true',
                    help='do not rebuild the website index after each guide')
    ap.add_argument('--allow-oversubscribe', action='store_true',
                    help='permit a planned worker footprint exceeding physical '
                         'cores (jobs x per-guide workers > cores). Off by '
                         'default: the preflight HARD-FAILS instead, so the '
                         'cache-rework ML-oversubscription bug cannot recur '
                         'silently. Only set this if you know what you are doing.')
    ap.add_argument('--iv-floor', type=int, default=DEFAULT_IV_FLOOR,
                    help='default per-stat IV floor for ALL species (default '
                         f'{DEFAULT_IV_FLOOR}). The FLOOR_10_SPECIES set is '
                         'always swept at 10 regardless of this.')
    ap.add_argument('--policy', choices=('pvpoke', 'pogodives'),
                    default=GUIDE_POLICY,
                    help='play on both seats of every battle (default '
                         '%(default)s, the GUIDE_POLICY constant).')
    a = ap.parse_args()

    def floor_for(sp):
        # Limited-availability mythicals: their real floor (10) wins even when
        # the run default is 12, so a plain full bake corrects them in one pass.
        return 10 if sp in FLOOR_10_SPECIES else a.iv_floor

    species = a.species if a.species else read_pool(a.pool)
    if a.skip_existing:
        kept = []
        for s in species:
            d = os.path.join(ROOT, 'userdata', 'website', 'articles',
                             f'{article_slug(s)}-ml-iv-guide')
            (print(f'skip (exists): {s}') if os.path.isdir(d) else kept.append(s))
        species = kept

    cores = physical_cores()
    # Default SERIAL: since the cache-rework each guide already fans across all
    # cores via iv_sweep, so the GL/UL pattern (one guide at a time, all cores)
    # is correct. --jobs / --reserve opt back into the legacy concurrent model.
    if a.jobs is not None:
        jobs = max(1, a.jobs)
    elif a.reserve is not None:
        jobs = max(1, cores - a.reserve)
    else:
        jobs = 1
    # Concurrency PREFLIGHT (do not rely on a human multiplying it out).
    # Each guide's iv_sweep fans across a Pool of (cores - reserve) workers
    # (capped by chunk count, ~100), so a single guide can use up to all cores;
    # the real footprint is jobs x per_guide_workers. HARD-FAIL if that exceeds
    # physical cores -- this is the code-level guard that makes the cache-rework
    # ML-oversubscription bug unable to recur silently (the resource-lens
    # hardening; see docs/predive_checklist.md). (Was min(cores, 16); the 16
    # cap was lifted in iv_sweep, so a guide now fans across all cores.)
    per_guide_workers = cores
    planned = jobs * per_guide_workers
    print(f'Concurrency preflight: {jobs} job(s) x {per_guide_workers} '
          f'workers/guide = {planned} planned workers vs {cores} physical cores.',
          flush=True)
    if planned > cores and not a.allow_oversubscribe:
        sys.exit(
            f'ABORT: planned worker footprint {planned} > {cores} physical '
            f'cores ({jobs} concurrent guides x {per_guide_workers} workers '
            f'each). Since the cache-rework one guide already saturates the '
            f'cores, so concurrent guides oversubscribe and risk OOM-killed / '
            f'incomplete guides. Use the default (serial, --jobs 1), or '
            f'pass --allow-oversubscribe to override.')
    print(f'Detected {cores} physical cores; running {jobs} guide(s) '
          f'{"serially" if jobs == 1 else "concurrently"} '
          f'(each fans across all cores via iv_sweep).')
    print(f'{len(species)} species to generate.', flush=True)
    print(f'Play on both seats: {a.policy}.', flush=True)
    floor10 = [s for s in species if s in FLOOR_10_SPECIES]
    if floor10:
        print(f'Sweeping at the 10/10/10 floor (limited-availability): '
              f'{", ".join(floor10)}', flush=True)
    print(flush=True)
    if not species:
        return

    results, t0 = [], time.time()
    cache_hit = cache_total = 0
    with ThreadPoolExecutor(max_workers=jobs) as ex:
        futs = {ex.submit(run_one, s, floor_for(s), a.policy): s
                for s in species}
        for n, fut in enumerate(as_completed(futs), 1):
            sp, ok, info, dt = fut.result()
            floor_tag = ' [floor 10]' if sp in FLOOR_10_SPECIES else ''
            print(f'[{n}/{len(species)}] {"OK  " if ok else "FAIL"} '
                  f'{sp}{floor_tag} ({dt / 60:.1f} min) {info}', flush=True)
            results.append((sp, ok, info))
            try:
                hit, total = guide_cache_hits(sp)
                cache_hit += hit
                cache_total += total
                print(timing_line(sp, dt, hit, total), flush=True)
            except Exception:
                pass  # timing is a courtesy; never cost a guide over it
            # Refresh the website index as each new guide lands. This loop runs
            # in the main thread, so the rebuilds are serialized (no race on
            # index.html) even though the dives ran concurrently.
            if ok and not a.no_index_refresh:
                subprocess.run([PY, INDEX], cwd=ROOT, capture_output=True)

    bad = [r for r in results if not r[1]]
    print(f'\nDone in {(time.time() - t0) / 60:.1f} min: '
          f'{len(results) - len(bad)} ok, {len(bad)} failed.')
    # Self-describing total, so a later ETA can tell a warm run from a cold one.
    pct = f' ({100 * cache_hit / cache_total:.0f}%)' if cache_total else ''
    print(f'ML timing: {time.time() - t0:.1f}s for {len(results)} guides, '
          f'sweep cache {cache_hit}/{cache_total} columns hit{pct}', flush=True)
    for sp, _, info in bad:
        print(f'  FAILED {sp}: {info}')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
