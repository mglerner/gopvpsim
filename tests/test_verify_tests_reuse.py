"""verify_tests.py reuses a recorded pass only for an unchanged state.

Pre-change every publish ran the fast tier (433 s on 2026-12-19) even
straight after the chain's own passing run on the same commit and site.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'scripts'))

import verify_tests as V  # noqa: E402


def _git(repo, *args):
    subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t',
                    *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / 'repo'
    (r / 'userdata' / 'website' / 'dive').mkdir(parents=True)
    (r / 'userdata' / 'website' / 'guides').mkdir()
    (r / 'userdata' / 'website' / 'dive' / 'index.html').write_text('page')
    (r / 'userdata' / 'website' / 'guides' / 'index.html').write_text('g')
    (r / 'userdata' / 'website' / 'index.html').write_text('i')
    (r / '.gitignore').write_text('userdata/\n')
    (r / 'code.py').write_text('x = 1\n')
    cache = tmp_path / 'cache'
    cache.mkdir()
    (cache / 'gamemaster.json').write_text('{}')
    try:
        _git(r, 'init', '-q')
    except (subprocess.CalledProcessError, FileNotFoundError):
        pytest.skip('git init not available here')
    _git(r, 'add', '.gitignore', 'code.py')
    _git(r, 'commit', '-q', '-m', 'one')
    return r, cache


def test_fingerprint_moves_with_what_the_tests_read(repo):
    r, cache = repo
    base = V.fingerprint(r, cache)
    assert base and V.fingerprint(r, cache) == base
    # the surfaces the publish rebuilds do not count
    (r / 'userdata' / 'website' / 'guides' / 'index.html').write_text('new!')
    (r / 'userdata' / 'website' / 'index.html').write_text('new!')
    # pre-fix: cups.html and support.html (build_website_index writes
    # them next to index.html) and Finder's .DS_Store moved the
    # fingerprint, so no publish ever reused a pass
    for name in ('cups.html', 'support.html', '.DS_Store'):
        (r / 'userdata' / 'website' / name).write_text('new!')
    assert V.fingerprint(r, cache) == base
    # a dive page does
    page = r / 'userdata' / 'website' / 'dive' / 'index.html'
    page.write_text('page2')
    moved = V.fingerprint(r, cache)
    assert moved != base
    # game data: content, not mtime
    gm = cache / 'gamemaster.json'
    os.utime(gm, (1, 1))
    assert V.fingerprint(r, cache) == moved
    gm.write_text('{"a": 1}')
    assert V.fingerprint(r, cache) != moved
    # a dirty tree is never fingerprinted; a new commit is a new one
    after = V.fingerprint(r, cache)
    (r / 'code.py').write_text('x = 2\n')
    assert V.fingerprint(r, cache) is None
    _git(r, 'commit', '-q', '-am', 'two')
    assert V.fingerprint(r, cache) not in (None, after)


def test_reuse_needs_the_variable_a_match_and_a_pass(tmp_path, monkeypatch):
    runs = []
    state = {'fp': 'A', 'rc': 0}
    monkeypatch.setattr(V, 'STAMP', tmp_path / 'stamp.json')
    monkeypatch.setattr(V, 'fingerprint', lambda: state['fp'])
    monkeypatch.setattr(V, 'run_pytest',
                        lambda: runs.append(1) or state['rc'])
    monkeypatch.delenv(V.REUSE_ENV, raising=False)
    assert V.main() == 0 and len(runs) == 1
    assert json.loads(V.STAMP.read_text())['fingerprint'] == 'A'
    assert V.main() == 0 and len(runs) == 2      # no variable: always runs
    monkeypatch.setenv(V.REUSE_ENV, '1')
    assert V.main() == 0 and len(runs) == 2      # reused
    state['fp'] = 'B'
    assert V.main() == 0 and len(runs) == 3      # changed: ran, re-recorded
    state['rc'] = 1
    state['fp'] = 'C'
    assert V.main() == 1 and not V.STAMP.exists()    # a fail voids it
    state.update(fp=None, rc=0)
    assert V.main() == 0 and len(runs) == 5 and not V.STAMP.exists()
