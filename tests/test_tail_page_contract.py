"""Value-level contract of a rendered deep-dive page.

A dive page carries three things a reader or the page's own JS consumes:

* embedded DATA: ``<script type="application/json">`` blocks, the leading
  ``var NAME = <json>;`` statements of a script block (``DATA``,
  ``SCORES_GZ``, ``ENERGY_GZ``), and JSON-valued ``data-*`` attributes;
* visible TEXT: text nodes outside script/style, with block-level element
  boundaries read as whitespace (that is how a browser lays them out);
* CODE: every other script body and every style block, byte for byte.

``canonical_page`` reduces a page to exactly those, parsed: JSON is compared
as values (key order, whitespace and number spelling that parses equal do
not matter; list order does), packed ``*_GZ`` grids are compared as their
decoded uint16 values (not as gzip/base64 bytes), and markup that a reader
cannot see (tag choice, attribute order, inter-tag whitespace) drops out.
So a change of page-data serialization or of non-visible markup passes, and
any change of an embedded value, of visible text or of JS/CSS fails.

The tests here:

* a self-test of ``canonical_page`` on a tiny hand-written page: format-only
  rewrites leave it equal, one changed value / word / JS byte does not;
* the shared ``small_dive_html`` render, reduced and digested: pins the
  current output (skips, like tests/test_hotpath_render_pin.py, when the
  PvPoke data cache has changed since the pin was taken).
"""
import base64
import gzip
import hashlib
import json
import os
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

import numpy as np
import pytest

import gopvpsim.data as data_module
from tests.conftest import SCRIPTS_DIR

PIN = (Path(__file__).resolve().parent / 'fixtures'
       / 'tail_small_dive_canonical.json')

# Elements whose start/end a browser renders as a break between the text on
# either side. Anything else (span, b, a, abbr, ...) is inline: text on both
# sides of it runs together.
_BLOCK_TAGS = frozenset("""
    address article aside blockquote br caption dd details dialog div dl dt
    fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6 header hr li
    main nav ol optgroup option p pre section select summary table tbody td
    textarea tfoot th thead tr ul
""".split())

_VAR_RE = re.compile(r'\s*(?:var|let|const)\s+([A-Za-z_$][\w$]*)\s*=\s*')
_JSON = json.JSONDecoder()


def _decode_packed(packed):
    """A page's packed-grid object, decoded through the shared page decoder
    (``score_pack``; a two-tier page may ship PvPoke-tier grids sparse,
    PLAN2 P4)."""
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    from deep_dive_lib import score_pack
    return {k: v.astype(int).tolist()
            for k, v in score_pack.decode_grids(packed).items()}


def _split_data_statements(body):
    """Peel leading ``var NAME = <json>;`` statements off a script body.

    Returns ``({name: value}, rest_of_body)``. A statement whose right-hand
    side is not JSON ends the data prefix; it and everything after it is
    code.
    """
    data = {}
    pos = 0
    while True:
        m = _VAR_RE.match(body, pos)
        if not m:
            break
        try:
            value, end = _JSON.raw_decode(body, m.end())
        except json.JSONDecodeError:
            break
        tail = re.match(r'\s*;', body[end:])
        if not tail:
            break
        if m.group(1).endswith('_GZ') and isinstance(value, dict):
            value = _decode_packed(value)
        data[m.group(1)] = value
        pos = end + tail.end()
    return data, body[pos:]


class _PageReader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.json_blocks = []      # (sorted attrs, value)
        self.var_data = []         # {name: value} per script block
        self.code = []             # ('script'|'style', attrs, body)
        self.attr_json = []        # (tag, attr name, value)
        self.text = []
        self._raw = None           # [tag, attrs, [chunks]] inside script/style

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for k, v in attrs:
            if k.startswith('data-') and v and v[:1] in '[{':
                try:
                    self.attr_json.append((tag, k, json.loads(v)))
                except json.JSONDecodeError:
                    pass
        if tag in ('script', 'style'):
            self._raw = [tag, a, []]
        elif tag in _BLOCK_TAGS:
            self.text.append(' ')

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in ('script', 'style'):
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in ('script', 'style') and self._raw is not None:
            t, a, chunks = self._raw
            self._raw = None
            body = ''.join(chunks)
            if t == 'script' and a.get('type') == 'application/json':
                self.json_blocks.append((sorted(a.items()), json.loads(body)))
                return
            if t == 'script':
                data, body = _split_data_statements(body)
                if data:
                    self.var_data.append(data)
            # Only the src of an external script is code; other attributes
            # (type, class, id) are markup.
            self.code.append((t, a.get('src'), body.strip()))
        elif tag in _BLOCK_TAGS:
            self.text.append(' ')

    def handle_data(self, d):
        if self._raw is not None:
            self._raw[2].append(d)
        else:
            self.text.append(d)


def _numbers(o):
    """Integral floats become ints: JSON ``3``, ``3.0`` and ``3e0`` are one
    number to the page's JS, so they must be one value here (and in the
    digest, which json.dumps would otherwise spell two ways)."""
    if isinstance(o, float) and o.is_integer():
        return int(o)
    if isinstance(o, dict):
        return {k: _numbers(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_numbers(v) for v in o]
    return o


def canonical_page(html):
    """Reduce a page to ``{'data', 'text', 'code'}`` (see module docstring).

    ``data`` and ``text`` are plain JSON-able values; ``code`` is a list of
    ``(kind, src, body)`` with each body stripped of leading/trailing
    whitespace only.
    """
    r = _PageReader()
    r.feed(html)
    r.close()
    text = ' '.join(''.join(r.text).split())
    return {
        'data': _numbers({'json_blocks': r.json_blocks,
                          'vars': r.var_data, 'attr_json': r.attr_json}),
        'text': text,
        'code': r.code,
    }


def canonical_digest(canon):
    """sha256 per part of a canonical page (stable JSON dump of each)."""
    def h(obj):
        blob = json.dumps(obj, sort_keys=True, separators=(',', ':'),
                          ensure_ascii=True)
        return hashlib.sha256(blob.encode()).hexdigest()
    return {'data': h(canon['data']), 'text': h(canon['text']),
            'code': h(canon['code'])}


def page_vars(canon, name):
    """The ``var NAME = ...`` value from the one script block declaring it."""
    found = [d[name] for d in canon['data']['vars'] if name in d]
    assert len(found) == 1, f'{name}: declared {len(found)} times'
    return found[0]


# ---------------------------------------------------------------------------
# Self-test of the reducer on a hand-written page
# ---------------------------------------------------------------------------

def _pack(values):
    raw = np.asarray(values, dtype='<u2').tobytes()
    return base64.b64encode(gzip.compress(raw, compresslevel=9,
                                          mtime=0)).decode()


_TINY = """<!DOCTYPE html><html><head><style>.a{color:red}</style></head>
<body><div class="x" data-t='{"k": [1, 2]}'><p>Hello <b>big</b> world</p>
<table><tr><td>500</td><td>412</td></tr></table></div>
<script type="application/json" class="mc">{"b": 2.5, "a": [3, 1]}</script>
<script>var DATA = {"species": "Marill", "n": 3};
var SCORES_GZ = {"0_pvpoke": "%s"};
function go() { return DATA.n; }</script></body></html>
""" % _pack([500, 0, 65535])


def test_reducer_reads_every_part_of_a_tiny_page():
    c = canonical_page(_TINY)
    assert c['text'] == 'Hello big world 500 412'
    assert c['data']['json_blocks'] == [[[['class', 'mc'],
                                          ['type', 'application/json']],
                                         {'a': [3, 1], 'b': 2.5}]]
    assert page_vars(c, 'DATA') == {'species': 'Marill', 'n': 3}
    assert page_vars(c, 'SCORES_GZ') == {'0_pvpoke': [500, 0, 65535]}
    assert c['data']['attr_json'] == [['div', 'data-t', {'k': [1, 2]}]]
    kinds = [(k, src) for k, src, _ in c['code']]
    assert kinds == [('style', None), ('script', None)]
    assert c['code'][1][2] == 'function go() { return DATA.n; }'


def test_reducer_ignores_serialization_and_hidden_markup():
    """Re-serialized JSON, re-gzipped grids at another level, reordered
    attributes, different inline tags and inter-tag whitespace: equal."""
    other = (_TINY
             .replace('{"b": 2.5, "a": [3, 1]}', '{"a":[3,1],\n"b":2.50}')
             .replace('{"species": "Marill", "n": 3}',
                      '{ "n" : 3.0e0 , "species" : "Marill" }')
             .replace('class="x" data-t', 'data-t')
             .replace("<b>big</b>", "<span class='em'>big</span>")
             .replace('<td>500</td><td>412</td>',
                      '\n  <td>500</td>\n  <td>412</td>\n'))
    raw = np.asarray([500, 0, 65535], dtype='<u2').tobytes()
    regz = base64.b64encode(gzip.compress(raw, compresslevel=1,
                                          mtime=7)).decode()
    other = other.replace(_pack([500, 0, 65535]), regz)
    assert other != _TINY
    assert canonical_page(other) == canonical_page(_TINY)
    assert canonical_digest(canonical_page(other)) == \
        canonical_digest(canonical_page(_TINY))


@pytest.mark.parametrize('old,new,part', [
    ('"n": 3}', '"n": 4}', 'data'),
    ('[3, 1]', '[1, 3]', 'data'),            # list order counts
    ('{"k": [1, 2]}', '{"k": [1, 3]}', 'data'),
    ('Hello <b>big</b>', 'Hello <b>bog</b>', 'text'),
    ('<td>500</td>', '<td>501</td>', 'text'),
    ('return DATA.n;', 'return DATA.n ;', 'code'),
    ('color:red', 'color:blue', 'code'),
])
def test_reducer_sees_every_value_text_and_code_change(old, new, part):
    assert old in _TINY
    a = canonical_digest(canonical_page(_TINY))
    b = canonical_digest(canonical_page(_TINY.replace(old, new, 1)))
    assert a[part] != b[part]
    assert {k for k in a if a[k] != b[k]} == {part}


def test_reducer_sees_a_changed_packed_value():
    other = _TINY.replace(_pack([500, 0, 65535]), _pack([500, 1, 65535]))
    assert canonical_digest(canonical_page(other))['data'] != \
        canonical_digest(canonical_page(_TINY))['data']


def test_inline_tags_do_not_split_words_and_blocks_do():
    assert canonical_page('<p>ab<span>cd</span></p>')['text'] == 'abcd'
    assert canonical_page('<td>ab</td><td>cd</td>')['text'] == 'ab cd'
    assert canonical_page('<p>ab</p>\n\n<p>cd</p>')['text'] == 'ab cd'


# ---------------------------------------------------------------------------
# The shared small dive, reduced
# ---------------------------------------------------------------------------

def _data_sha():
    h = hashlib.sha256()
    for p in sorted(data_module.CACHE_DIR.glob('*.json')):
        h.update(p.name.encode())
        h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def normalize_run_specific(html):
    """Blank what legitimately differs run to run: output paths echoed into
    the command line and embedded sprite images (fetched art)."""
    html = re.sub(r'--html \S+', '--html OUT', html)
    return re.sub(r'data:image/[a-z+]+;base64,[A-Za-z0-9+/=]+',
                  'data:SPRITE', html)


@pytest.mark.render
def test_small_dive_page_reduces_to_real_content(small_dive_html):
    c = canonical_page(normalize_run_specific(small_dive_html))
    data = page_vars(c, 'DATA')
    scores = page_vars(c, 'SCORES_GZ')
    n = data['nIvs'] * data['nScenarios'] * data['nOpponents']
    assert n > 0 and scores
    for key, grid in scores.items():
        assert len(grid) == n, key
    # A real grid: many distinct scores (Marill loses every matchup here, so
    # no win/loss mix is asserted).
    first = next(iter(scores.values()))
    assert len(set(first)) > 5
    assert len(c['text']) > 5_000
    assert sum(len(b) for _, _, b in c['code']) > 100_000


@pytest.mark.render
def test_small_dive_page_values_are_pinned(small_dive_html):
    """Pins the current output, as parsed values (data, visible text, code),
    so a re-serialization of page data or a hidden-markup change passes and a
    changed value, word or JS/CSS byte fails.

    Re-pin: GOPVPSIM_REPIN_TAIL=1 python -m pytest
    tests/test_tail_page_contract.py
    """
    got = canonical_digest(canonical_page(
        normalize_run_specific(small_dive_html)))
    got['data_cache_sha256'] = _data_sha()
    if os.environ.get('GOPVPSIM_REPIN_TAIL'):
        PIN.write_text(json.dumps(got, indent=1, sort_keys=True) + '\n')
        return
    want = json.loads(PIN.read_text())
    if got['data_cache_sha256'] != want['data_cache_sha256']:
        pytest.skip('PvPoke data cache changed since the pin; re-pin with '
                    'GOPVPSIM_REPIN_TAIL=1 python -m pytest '
                    'tests/test_tail_page_contract.py')
    for part in ('data', 'text', 'code'):
        assert got[part] == want[part], (
            f'small-dive page {part} changed with the data cache unchanged')
