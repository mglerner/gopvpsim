"""A crashed sandbox URL driver is run again instead of failing the dive.

Pre-fix (`pvpoke_sandbox._verify_batch` before 2026-12-18) one non-zero
node exit raised ``RuntimeError('url driver failed')`` at once: the dive
exited 1, and ``run_website_dives.py`` stops a bake at the first failed
dive. Node exited that way twice on 2026-12-18 in Malamar GL's link
verify (right after 'gamemaster loaded', no message) and the rerun passed
with the same counts both times.
"""
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

import pvpoke_sandbox as S  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which('node') is None,
                                reason='node not installed')

# A stand-in driver: exits 3 until it has run CRASHES times (counted in a
# file beside it), then answers one JSON line per URL like the real one.
_DRIVER = r"""
const fs = require('fs'), path = require('path');
const f = path.join(__dirname, 'runs');
const n = fs.existsSync(f) ? +fs.readFileSync(f, 'utf8') : 0;
fs.writeFileSync(f, String(n + 1));
if (n < CRASHES) { console.error('gamemaster loaded'); process.exit(3); }
for (const u of fs.readFileSync(0, 'utf8').split('\n'))
    if (u) console.log(JSON.stringify({url: u}));
"""


def _driver(tmp_path, crashes):
    d = tmp_path / 'driver.js'
    d.write_text(_DRIVER.replace('CRASHES', str(crashes)))
    return d


def test_a_crashed_driver_is_run_again(tmp_path):
    """Two crashes, then success: the batch comes back whole and in
    order, with one warning per crash. Pre-fix: RuntimeError on the first
    crash (runs == 1)."""
    d = _driver(tmp_path, S.VERIFY_BATCH_TRIES - 1)
    urls = ['a', 'b', 'c']
    with pytest.warns(RuntimeWarning, match='exited 3') as seen:
        got = S.verify_urls(urls, driver=d)
    assert got == [{'url': u} for u in urls]
    assert len(seen) == S.VERIFY_BATCH_TRIES - 1
    assert int((tmp_path / 'runs').read_text()) == S.VERIFY_BATCH_TRIES


def test_a_driver_that_keeps_crashing_still_raises(tmp_path):
    """The retry is bounded: a driver that never succeeds raises with its
    exit code and stderr after VERIFY_BATCH_TRIES runs."""
    d = _driver(tmp_path, 99)
    with pytest.warns(RuntimeWarning):
        with pytest.raises(RuntimeError, match=r'(?s)exit 3.*gamemaster loaded'
                           ) as e:
            S.verify_urls(['a'], driver=d)
    assert str(S.VERIFY_BATCH_TRIES) in str(e.value)
    assert int((tmp_path / 'runs').read_text()) == S.VERIFY_BATCH_TRIES
