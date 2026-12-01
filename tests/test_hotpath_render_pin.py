"""Byte pin of the shared small deep-dive render (``small_dive_html``).

Pins the current output. The render half of a cold dive (narrative,
analysis sections, aggregate_flips, boundaries, clusters, score packing,
page assembly) is single-core and a prime speed target; its contract is
"the page bytes do not move". The small dive in tests/conftest.py takes
options a website dive does not (``--policy both``, ``--energy-lead on``,
``--opp-ivs both``), so this pin covers render branches a website-style
benchmark dive never reaches. It costs nothing extra: the render is the
session fixture the @render tests already share.

Normalized before hashing: the ``--html <tmp path>`` echoed into the page's
command line (pytest's tmp dir differs per run) and embedded sprite images
(fetched art, not code output).

Input guard: the page reads the PvPoke data cache live (gamemaster,
rankings, groups), so the pin records a digest of those files. When the
cache has been refreshed since the pin, the test SKIPS with the re-pin
command instead of failing -- a data refresh is not a code regression.
With unchanged data, any byte difference fails.

Re-pin: GOPVPSIM_REPIN_HOTPATH=1 python -m pytest tests/test_hotpath_render_pin.py
"""
import hashlib
import json
import os
import re
from pathlib import Path

import pytest

import gopvpsim.data as data_module

PIN = Path(__file__).resolve().parent / 'fixtures' / 'hotpath_small_dive_html.json'


def _normalized_sha(html):
    html = re.sub(r'--html \S+', '--html OUT', html)
    html = re.sub(r'data:image/[a-z+]+;base64,[A-Za-z0-9+/=]+', 'data:SPRITE', html)
    return hashlib.sha256(html.encode()).hexdigest()


def _data_sha():
    h = hashlib.sha256()
    for p in sorted(data_module.CACHE_DIR.glob('*.json')):
        h.update(p.name.encode())
        h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


@pytest.mark.render
def test_small_dive_html_bytes_are_pinned(small_dive_html):
    assert len(small_dive_html) > 100_000          # a real page, not a stub
    got = {'html_sha256': _normalized_sha(small_dive_html),
           'data_sha256': _data_sha()}
    if os.environ.get('GOPVPSIM_REPIN_HOTPATH'):
        PIN.write_text(json.dumps(got, indent=1) + '\n')
        return
    want = json.loads(PIN.read_text())
    if got['data_sha256'] != want['data_sha256']:
        pytest.skip('PvPoke data cache changed since the pin; re-pin with '
                    'GOPVPSIM_REPIN_HOTPATH=1 python -m pytest '
                    'tests/test_hotpath_render_pin.py')
    assert got['html_sha256'] == want['html_sha256'], (
        'small-dive page bytes changed with the data cache unchanged: a code '
        'change moved the rendered output')
