#!/usr/bin/env python
"""Ship gate: run the fast test suite (pytest -m 'not slow').

Added by the 2026-08-09 test-suite review, Phase 1 ("mechanize"): the
1,782-test contract layer previously ran only when a session remembered
to run it -- no gate on any publish path ever invoked pytest.

Two checks in one gate:

1. node must be on PATH. 19 JS-parity tests across 8 files skipif on
   missing node; on a ship machine that silent skip would greenlight
   5,400+ LOC of shipped JS with zero coverage (review finding F4).
   The per-test skipifs stay (dev machines without node still get a
   green local run); the GATE is where absence must be loud.
2. ``pytest tests -q -m 'not slow'`` -- the fast tier. The ``slow``
   marker holds the full gamemaster sweep and the blob-backed render
   tests; everything else runs.

   BUDGET ~5 MINUTES (310 s measured 2026-09-22 on an idle 18-core
   machine: 2,751 passed, 8 skipped, 156 deselected, 13 xfailed).
   Assume ~1.4x on a busy machine -- the previous 397 s baseline
   measured 549 s under load. This gate runs three times per
   bake->publish cycle -- as the overnight chain's own last step
   (overnight_redive.sh step 9, or phase2_preship.sh), again in the
   morning check (verify_overnight.py [4/5]), and again in
   publish_website.sh (skipped under --partial) -- all via run_ship_gates.SHIP_GATES, so a stale
   number here is unexplained wait, three times over. It said "~44s"
   until 2026-09-20 and "~7 min" until 2026-09-22, when the five
   fast-tier tests over ~10 s picked up `@pytest.mark.slow`
   (397 s -> 310 s).

   If it needs to come down further, the lever is
   `tests/test_deep_dive_brief.py`: ~245 s of the 310, about 170
   blob-backed tests at 1-9 s each, none individually over ~10 s.
   Marking the module `slow` would take this gate to roughly 1 min but
   drops ~170 published-prose contracts out of every publish path --
   a coverage call, not a timing one. NOT the lever: `@pytest.mark.
   render` on the `small_dive_html` consumers (25 s of shared session
   fixture). The testing policy keeps `render` separate from `slow`,
   and `-m "not slow"` does not deselect it, so marking one consumer
   slow just moves the render onto the next one.

Reusing a pass (GOPVPSIM_REUSE_TEST_PASS=1, set by publish_website.sh
only). Every passing run records a fingerprint of what the tests read, in
``userdata/.tests_pass_stamp.json``. With the variable set, a run whose
fingerprint equals the recorded one prints that and exits 0 without
running pytest. So a publish straight after a bake, or a second publish,
does not repeat the ~7 minutes; any change runs the suite. The fingerprint
(``fingerprint``) is: the commit, with a clean tree required (a dirty tree
is never reused or recorded); the interpreter; name, size and mtime of
every file under the artifact dirs the tests read (``ARTIFACT_ROOTS``),
except the site surfaces the publish rebuilds from them on every run
(``REBUILT``); and the content of the game-data cache's top-level JSON
files. The chain and verify_overnight.py never set the variable: they
always run the suite.

Exit 0 iff both pass.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STAMP = REPO_ROOT / 'userdata' / '.tests_pass_stamp.json'
REUSE_ENV = 'GOPVPSIM_REUSE_TEST_PASS'
# Untracked artifacts the suite reads (local_artifacts / render tests).
ARTIFACT_ROOTS = ('userdata/website', 'userdata/replay',
                  'userdata/meta_export', 'userdata/certify',
                  'userdata/strat_grid')
# Rebuilt by publish_website.sh on every run from the commit's code and the
# dirs above, so their mtimes move while nothing the tests see has.
REBUILT = ('userdata/website/index.html', 'userdata/website/cups.html',
           'userdata/website/support.html', 'userdata/website/guides',
           'userdata/website/meta')


def _data_cache_dir():
    sys.path.insert(0, str(REPO_ROOT / 'src'))
    from gopvpsim.data import CACHE_DIR
    return CACHE_DIR


def fingerprint(repo=REPO_ROOT, cache_dir=None):
    """Digest of everything a fast-tier result depends on, or None when
    the tree is dirty or not a git checkout (no reuse, no record)."""
    def git(*args):
        r = subprocess.run(['git', *args], cwd=repo, capture_output=True,
                           text=True)
        return r.stdout if r.returncode == 0 else None
    head, dirty = git('rev-parse', 'HEAD'), git('status', '--porcelain')
    if not head or dirty is None or dirty.strip():
        return None
    h = hashlib.sha256()
    h.update(f'{head.strip()}\n{sys.version}\n'.encode())
    skip = tuple(Path(repo, r) for r in REBUILT)
    for root in ARTIFACT_ROOTS:
        for dp, dns, fns in os.walk(Path(repo, root)):
            dns[:] = sorted(d for d in dns if Path(dp, d) not in skip)
            for fn in sorted(fns):
                f = Path(dp, fn)
                if f in skip or fn == '.DS_Store':
                    continue
                st = f.stat()
                h.update(f'{f.relative_to(repo)}\t{st.st_size}\t'
                         f'{st.st_mtime_ns}\n'.encode())
    cache_dir = Path(cache_dir or _data_cache_dir())
    for f in sorted(cache_dir.glob('*.json')):
        h.update(f'{f.name}\t'.encode())
        h.update(hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()


def run_pytest():
    return subprocess.run(
        [sys.executable, '-m', 'pytest', str(REPO_ROOT / 'tests'),
         '-q', '-m', 'not slow'],
        cwd=REPO_ROOT).returncode


def main(argv=None):
    if shutil.which('node') is None:
        print('SHIP GATE: node not on PATH -- the JS-parity tests would '
              'silently skip (19 tests / 8 files covering the shipped JS). '
              'Install node or fix PATH before shipping.', file=sys.stderr)
        return 1
    fp = fingerprint()
    if fp and os.environ.get(REUSE_ENV) == '1' and STAMP.exists():
        rec = json.loads(STAMP.read_text())
        if rec.get('fingerprint') == fp:
            print(f'verify_tests: reusing the pass of {rec.get("when")} '
                  f'(same commit, same artifacts and game data; '
                  f'{rec.get("summary", "")})')
            return 0
    # The fingerprint is taken BEFORE the run: if the suite itself moved an
    # artifact, the next run will not match and runs again.
    rc = run_pytest()
    if rc == 0 and fp:
        STAMP.write_text(json.dumps(
            {'fingerprint': fp, 'when': time.strftime('%Y-%m-%d %H:%M:%S'),
             'summary': 'fast tier passed'}) + '\n')
    elif STAMP.exists():
        STAMP.unlink()      # a fail or an unrecordable run voids the record
    return rc


if __name__ == '__main__':
    sys.exit(main())
