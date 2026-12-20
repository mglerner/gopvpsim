"""The one Play toggle on a dive page (PLAN2 4.1 / 4.3 P2; CRITIQUE2 F3,
F4, fixes 7 and 8).

A page that bakes both policy tiers (PvPoke play and the PoGoDives strat)
carries one Play control in the header, where a one-tier page says
"Policy: pvpoke_dp"; it opens on the play the analysis was computed on
(``DATA.analysisMode``), and a line under the header names that play. A
page whose tiers give identical results gets a static sentence instead of
a select. The view note and the opponent-filter rows read ``DATA.tierDiff``
(P1); their wording hedges (a PvPoke-vs-strat grid cannot tell an
opponent's better play from this Pokemon's own rule), and the mirror row
says it is the mirror.

Pre-fix values (the commit before P2, MEASURED on the fixture renders and
on a full re-render of the P10 report's Malamar strat-analysis blob):

- raw mode strings in readable text: 6 lines on the both-tier strat
  fixture page (e.g. ``pvpoke:pogodives Malamar . 0v0 . win``, ``Opp IVs:
  pvpoke:pogodives``), 152 on the P10 Malamar landing page; 0 after.
- the page opened on ``oppIvMode: 'pvpoke'`` with the select's first
  option "PvPoke default" selected, while the cards came from the strat.
- no page text named the play the analysis used; the header said
  "Policy: pvpoke_dp" on every page.
- methodology called a ``rank1:nobait`` (or ``rank1:pogodives``) view
  "PvPoke's default IVs" (it tested ``=== 'rank1'``).
- cluster labels applied at ``DATA.oppIvModes[0]`` (PvPoke play), though
  they are baked on the analysis mode.
"""
import copy
import html as htmlmod
import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.conftest import load_deep_dive

dd = load_deep_dive()                       # puts scripts/ on sys.path
import deep_dive_brief as B                 # noqa: E402
import deep_dive_card                       # noqa: E402
import deep_dive_rendering as R             # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / 'scripts' / 'deep_dive_engine.js'
STRAT = 'pvpoke:pogodives'
# A raw strat mode string, tolerant of every axis tag.
DOT = ' \u00b7 '           # the subtitle separator
RAW_STRAT = re.compile(r'\b(?:pvpoke|rank1)(?::[a-z0-9]+)*:pogodives\b')


# ---------------------------------------------------------------------------
# Python label helpers (fast)
# ---------------------------------------------------------------------------

def test_mode_without_policy():
    assert R.mode_without_policy('rank1:nobait:e1:pogodives') == 'rank1:nobait:e1'
    assert R.mode_without_policy(STRAT) == 'pvpoke'
    for m in ('pvpoke', 'rank1:nobait', 'pvpoke:e2'):
        assert R.mode_without_policy(m) == m


def test_brief_mode_prose_reads_through_the_policy_tag():
    # Pre-fix the brief printed MODE_PROSE.get(m, m): the raw string.
    assert B.MODE_PROSE.get(STRAT, STRAT) == STRAT
    assert B.mode_prose(STRAT) == B.MODE_PROSE['pvpoke']
    assert (B.mode_prose('rank1:nobait:pogodives', B.HEADLINE_MODE_PROSE)
            == B.HEADLINE_MODE_PROSE['rank1:nobait'])
    assert B.mode_prose('pvpoke:nobait') == B.MODE_PROSE['pvpoke:nobait']
    # the "reverses under" clause names settings, not raw strings
    info = {'modes_fail': ['rank1:pogodives', 'rank1:nobait:pogodives'],
            'modes_total': 4, 'modes_ok': 2}
    clause = B._reverses_clause(info)
    assert not RAW_STRAT.search(clause)
    assert 'rank-1' in clause and 'baiting or not' in clause


def test_matchup_subtitle_names_the_opponent_ivs():
    cat = SimpleNamespace(name='x', matchup_conditions=[
        {'opponent': 'Lanturn', 'opponent_ivs': STRAT, 'scenario': (0, 0),
         'outcome': 'win', 'bait': 'bait'},
        {'opponent': 'Lanturn', 'opponent_ivs': 'rank1:pogodives',
         'scenario': (1, 1), 'outcome': 'win', 'bait': 'bait'}])
    got = R.matchup_subtitle(cat)
    # pre-fix: 'pvpoke:pogodives Lanturn . 0v0 . win | rank1:pogodives ...'
    assert got == ('PvPoke default Lanturn' + DOT + '0v0' + DOT + 'win | rank 1 Lanturn'
                   + DOT + '1v1' + DOT + 'win')
    pv = SimpleNamespace(name='x', matchup_conditions=[
        dict(cat.matchup_conditions[0], opponent_ivs='pvpoke')])
    assert R.matchup_subtitle(pv) == ('PvPoke default Lanturn' + DOT + '0v0'
                                       + DOT + 'win')


# ---------------------------------------------------------------------------
# JS helpers in node, against the Python twins (fast)
# ---------------------------------------------------------------------------

_JS_FUNCS = ('parseModeBase', 'parseModeBait', 'parseModeEnergy',
             'parseModePolicy', 'composeMode', 'analysisPageMode',
             'winsScoreMode', 'playWanted', '_selHasValue',
             'playApplyStored', 'playDiffEntry', '_playIvTxt',
             'playRowTitle', 'updatePlayNotes')


def _js_source():
    text = JS.read_text()
    out = []
    for fn in _JS_FUNCS:
        hits = re.findall(r'function %s\([^)]*\)\s*\{.*?\n\}' % fn, text, re.S)
        assert len(hits) == 1, fn
        out.append(hits[0])
    for var in ('PLAY_HASH_KEY', 'PLAY_STORE_KEY'):
        m = re.search(r"var %s = '[^']*';" % var, text)
        assert m, var
        out.append(m.group(0))
    return '\n'.join(out)


# A minimal page: selects with options, a localStorage, a hash, and the
# two note hosts. getScoreKey is the engine's at the L50 view.
_FAKE_DOM = r"""
function Sel(values, value) { this.options = values.map(function(v) { return {value: v}; });
  this.value = value === undefined ? values[0] : value; }
function Span(oi) { this.textContent = ''; this.title = '';
  this.getAttribute = function() { return String(oi); }; }
var _els = {}, _marks = [], _store = {};
var document = {
  getElementById: function(id) { return _els[id] || null; },
  querySelectorAll: function() { return _marks; } };
var window = { localStorage: { getItem: function(k) { return _store[k] || null; },
                               setItem: function(k, v) { _store[k] = v; } } };
var location = { hash: '' };
function getScoreKey(mi, mode) { return mi + '_' + mode; }
"""


def _node(program):
    res = subprocess.run(['node', '-e', _JS_FUNCS_SRC() + _FAKE_DOM + program],
                         capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


def _JS_FUNCS_SRC():
    return _js_source() + '\n'


_PAGE_CASES = [
    ({'oppIvModes': ['pvpoke', 'pvpoke:nobait']}, None),
    ({'oppIvModes': ['pvpoke', STRAT, 'rank1', 'rank1:pogodives'],
      'analysisMode': STRAT}, STRAT),
    ({'oppIvModes': ['pvpoke', STRAT], 'analysisMode': 'pvpoke'}, 'pvpoke'),
    # --bait off: the analysis mode is not a page mode -> first of its tier
    ({'oppIvModes': ['pvpoke:nobait', 'pvpoke:nobait:pogodives'],
      'analysisMode': STRAT}, 'pvpoke:nobait:pogodives'),
    ({'oppIvModes': ['pvpoke:nobait', 'pvpoke:nobait:pogodives'],
      'analysisMode': 'pvpoke'}, 'pvpoke:nobait'),
    # no page mode of the recorded tier -> every mode, the first
    ({'oppIvModes': [STRAT, 'rank1:pogodives'], 'analysisMode': 'pvpoke'},
     STRAT),
]


@pytest.mark.node
def test_analysis_page_mode_js_equals_python():
    got = _node('console.log(JSON.stringify(%s.map(analysisPageMode)));'
                % json.dumps([c for c, _ in _PAGE_CASES]))
    for (data, want), js in zip(_PAGE_CASES, got):
        py = R.analysis_page_mode(data, default=data['oppIvModes'][0])
        assert js == py, data
        if want:
            assert js == want


@pytest.mark.node
def test_play_wanted_precedence_and_wins_mode():
    got = _node("""
var state = {oppIvMode: 'rank1:nobait:e1:pogodives'};
var w1 = winsScoreMode('pvpoke'), w2 = winsScoreMode('rank1');
state.oppIvMode = 'rank1:nobait';
var w3 = winsScoreMode('pvpoke');
console.log(JSON.stringify([
  playWanted('#bc=x&play=pvpoke', 'pogodives', 'pogodives'),
  playWanted('#play=bogus', 'pvpoke', 'pogodives'),
  playWanted('', 'junk', 'pogodives'),
  playWanted('', null, 'pvpoke'),
  playWanted('#play=%', 'pvpoke', 'pogodives'),
  w1, w2, w3]));""")
    # '#play=%' (a malformed escape): pre-fix URIError, and the page's
    # boot died before its first updateView; now ignored like any unknown
    # value (the stored choice wins).
    assert got == ['pvpoke', 'pvpoke', 'pogodives', 'pvpoke', 'pvpoke',
                   STRAT, 'rank1:pogodives', 'pvpoke']


_APPLY = """
var DATA = %s;
var state = {oppIvMode: %s, movesetIdx: 0};
_els['oppiv-sel'] = new Sel(['pvpoke', 'rank1']);
_els['bait-sel'] = new Sel(['bait', 'nobait']);
_els['energy-sel'] = new Sel(['0', '1']);
if (%s) _els['policy-sel'] = new Sel(['pogodives', 'pvpoke'], %s);
location.hash = %s; if (%s) _store['pgd.play'] = %s;
playApplyStored();
var p = _els['policy-sel'];
console.log(JSON.stringify(composeMode(_els['oppiv-sel'].value, _els['bait-sel'].value,
  parseInt(_els['energy-sel'].value), p ? p.value : parseModePolicy(state.oppIvMode))));
"""


def _apply(data, init, sel=True, selected='pogodives', hash_='', stored=None):
    return _node(_APPLY % (json.dumps(data), json.dumps(init),
                           json.dumps(sel), json.dumps(selected),
                           json.dumps(hash_), json.dumps(stored is not None),
                           json.dumps(stored)))


@pytest.mark.node
def test_play_apply_stored_opens_on_the_analysis_mode():
    two = {'tierDiff': {'0_pvpoke': {}}}
    # the page default (server-selected option) wins with no hash / store
    assert _apply(two, STRAT) == STRAT
    assert _apply(two, 'pvpoke', selected='pvpoke') == 'pvpoke'
    # an analysis mode that is not each select's first option: the axis
    # selects follow it (pre-fix they stayed on their first options)
    assert _apply(two, 'rank1:nobait:e1:pogodives') == 'rank1:nobait:e1:pogodives'
    # hash over store over default
    assert _apply(two, STRAT, stored='pvpoke') == 'pvpoke'
    assert _apply(two, STRAT, hash_='#play=pogodives',
                  stored='pvpoke') == STRAT
    assert _apply(two, 'pvpoke', selected='pvpoke',
                  hash_='#play=pogodives') == STRAT
    # no select (identical tiers): stays on the opening play
    assert _apply(two, STRAT, sel=False, stored='pvpoke') == STRAT
    # a one-tier page is untouched: selects keep their first options
    assert _apply({}, 'rank1:nobait', sel=False) == 'pvpoke'


@pytest.mark.node
def test_play_notes_row_wording():
    entry = {'n': [0, 5, 3], 'up': [0, 1, 0], 'down': [0, 2, 1],
             'rank1': {'pvpoke': 1, 'pogodives': 0}, 'mirrorDown': 2}
    got = _node("""
var DATA = {tierDiff: {'0_pvpoke': %s}, mirrorOppIdxs: [2],
            oppIvModes: ['pvpoke', 'pvpoke:pogodives'], analysisMode: 'pvpoke:pogodives',
            ivA: [0, 1], ivD: [15, 14], ivS: [15, 13]};
var state = {oppIvMode: 'pvpoke', movesetIdx: 0};
_els['policy-sel'] = new Sel(['pogodives', 'pvpoke'], 'pvpoke');
_els['play-view-note'] = {textContent: ''};
_marks = [new Span(0), new Span(1), new Span(2)];
updatePlayNotes();
var out = {note: _els['play-view-note'].textContent,
           marks: _marks.map(function(m) { return [m.textContent, m.title]; })};
state.oppIvMode = 'rank1';
updatePlayNotes();
out.missing = [_els['play-view-note'].textContent, _marks[0].textContent];
console.log(JSON.stringify(out));""" % json.dumps(entry))
    note = got['note']
    assert '1/14/13 on the PvPoke strategy, 0/15/15 on the PoGoDives strategy' in note
    assert '2 spreads win fewer mirror matches' in note
    assert 'stay as computed on the PoGoDives strategy.' in note
    (t0, h0), (t1, h1), (t2, h2) = got['marks']
    assert t0 == 'same under both' and 'Same results' in h0
    assert t1 == 'differs' and 'usually this opponent' in h1
    # tierDiff sums over every shield scenario; pre-fix the hover said
    # 'In this view 5 results ...', false once a single scenario is picked
    assert h1.startswith('Across all shield scenarios, 5 results')
    assert 'In this view' not in h1 + h2
    assert 'over all opponents and shield scenarios' in note
    assert 'in this view' not in note.lower()
    assert 'cannot tell the two apart' in h1 and 'mirror' not in h1
    # the mirror row takes the mirror caveat, not the opponent sentence
    assert t2 == 'differs' and 'mirror match' in h2
    assert 'usually this opponent' not in h2
    # a view with no tierDiff entry writes nothing
    assert got['missing'] == ['', '']


# ---------------------------------------------------------------------------
# Rendered pages (tests/conftest.py both_tier_state: Malamar, tiers differ)
# ---------------------------------------------------------------------------

def _single_tier(state, tier):
    st = copy.deepcopy(state)
    keep = [m for m in st['opp_iv_modes'] if R.parse_policy(m) == tier]
    st['opp_iv_modes'] = keep
    for md in st['moveset_data']:
        for key in ('scores', 'scores_l51', 'energy', 'energy_l51',
                    'scores_base'):
            if isinstance(md.get(key), dict):
                md[key] = {m: v for m, v in md[key].items() if m in keep}
    st.pop('tier_diff', None)
    return st


def _identical_tiers(state):
    """The dive as if its strat grids equalled its PvPoke grids."""
    st = copy.deepcopy(state)
    for md in st['moveset_data']:
        for key in ('scores', 'scores_l51', 'energy', 'energy_l51'):
            grids = md.get(key)
            if isinstance(grids, dict):
                for m in list(grids):
                    if R.parse_policy(m) == 'pogodives':
                        grids[m] = list(grids[R.mode_without_policy(m)])
    return st


@pytest.fixture(scope='module')
def pages(both_tier_state, tmp_path_factory):
    pv = copy.deepcopy(both_tier_state)
    pv['analysis_mode'] = 'pvpoke'
    cases = {'strat': both_tier_state, 'pvpoke': pv,
             'single': _single_tier(pv, 'pvpoke'),
             'same': _identical_tiers(both_tier_state),
             'stratonly': _single_tier(both_tier_state, 'pogodives')}
    cases['linked'] = both_tier_state       # a site with the strategy page
    out = {}
    for name, state in cases.items():
        st = copy.deepcopy(state)
        root = tmp_path_factory.mktemp(name)
        if name == 'linked':
            art = root / 'articles' / dd.STRAT_PAGE_SLUG
            art.mkdir(parents=True)
            (art / 'index.html').write_text('x')
            (root / 'dive').mkdir()
            root = root / 'dive'
        st['html_path'] = str(root / 'page.html')
        st['split_movesets'] = False
        st.pop('card_path', None)
        R._flip_toggle_seq = 0
        deep_dive_card._toggle_seq = 0
        dd.render_dive_html(st)
        out[name] = Path(st['html_path']).read_text()
    return out


def visible_lines(page):
    """The page's readable text, one line per block element (scripts and
    styles dropped; tag text joined)."""
    h = re.sub(r'<script\b.*?</script>', ' ', page, flags=re.S)
    h = re.sub(r'<style\b.*?</style>', ' ', h, flags=re.S)
    h = re.sub(r'<(br|p|div|li|tr|h[1-6]|section|details|summary|table)\b',
               r'\n<\1', h)
    t = htmlmod.unescape(re.sub(r'<[^>]+>', ' ', h))
    return [ln for ln in (re.sub(r'\s+', ' ', x).strip()
                          for x in t.split('\n')) if ln]


def _raw_hits(page):
    return [ln for ln in visible_lines(page) if RAW_STRAT.search(ln)]


def _init_mode(page):
    return re.search(r"oppIvMode: '([^']*)'", page).group(1)


def _data(page):
    return json.loads(re.search(r'var DATA = (\{.*?\});\n', page).group(1))


def test_raw_scan_self_test():
    planted = '<p>Opp IVs: rank1:nobait:e1:pogodives</p><p>pvpoke ok</p>'
    assert _raw_hits(planted) == ['Opp IVs: rank1:nobait:e1:pogodives']
    assert not _raw_hits('<script>var m = "pvpoke:pogodives";</script>')


@pytest.mark.render
def test_strat_page_text_has_no_raw_mode_strings(pages):
    page = pages['strat']
    assert STRAT in _data(page)['oppIvModes']     # the page has the strat
    assert _raw_hits(page) == []                  # MEASURED pre-fix: 6
    lines = visible_lines(page)
    # positive controls: the canonical replacements are on the page
    assert sum(DOT + '0v0' + DOT + 'win' in ln and 'PvPoke default ' in ln
               for ln in lines) >= 1
    assert any('Opp IVs: pvpoke | Strategy: PoGoDives (both sides)' in ln
               for ln in lines)
    assert any(ln.startswith('Opponent-IV settings baked: PvPoke-default '
                             'opponent IVs') for ln in lines)


@pytest.mark.render
def test_page_opens_on_the_analysis_play(pages):
    for name, policy in (('strat', 'pogodives'), ('pvpoke', 'pvpoke')):
        page = pages[name]
        data = _data(page)
        assert data['defaultPolicy'] == policy
        # pre-fix both opened on 'pvpoke' with "PvPoke default" first
        assert R.parse_policy(_init_mode(page)) == policy
        assert _init_mode(page) == R.analysis_page_mode(data, default='x')
        sel = re.search(r'<select id="policy-sel"[^>]*>(.*?)</select>',
                        page).group(1)
        assert re.findall(r'value="(\w+)"( selected)?', sel) == [
            ('pogodives', ' selected' if policy == 'pogodives' else ''),
            ('pvpoke', ' selected' if policy == 'pvpoke' else '')]
        note = re.search(r'<p class="meta" id="play-note">(.*?)<span',
                         page).group(1)
        assert note.endswith('computed on ' + R.PLAY_COMPUTED_ON[policy]
                             + ', played by both sides.')
        assert 'Policy: pvpoke_dp' not in page
        assert page.count('id="policy-sel"') == 1
        # the old axis select (<label>Strategy: ...) is gone; the one
        # control is the header's policy-sel
        assert '<label>Strategy: ' not in page


@pytest.mark.render
def test_strategy_note_links_the_strategy_page_when_on_the_site(pages):
    link = ('<a id="strat-page-link" href="../articles/pogodives-strat/">'
            'What the PoGoDives strategy is</a>.')
    assert pages['linked'].count(link) == 1
    # no dead link on a site without the page (pre-change: no link at all)
    assert 'strat-page-link' not in pages['strat']
    assert pages['linked'].replace(' ' + link, '') == pages['strat']


@pytest.mark.render
def test_single_tier_and_identical_tier_pages(pages):
    single = pages['single']
    assert 'Policy: pvpoke_dp' in single
    assert 'id="play-note"' not in single and 'id="policy-sel"' not in single
    assert _init_mode(single) == 'pvpoke'
    same = pages['same']
    assert ('Strategy: PoGoDives and PvPoke strategies give identical '
            'results on this page') in same
    assert 'id="policy-sel"' not in same
    assert _init_mode(same) == STRAT
    # the strat page: its own tiers differ, so it carries the select
    assert not dd.tier_diff.no_difference(_data(pages['strat'])['tierDiff'])


@pytest.mark.render
@pytest.mark.node
def test_rendered_both_tier_pages_compose_their_analysis_mode(pages):
    """The F3 node test: on each rendered both-tier page, the engine's
    boot (playApplyStored, then updateView's composition from the selects)
    lands on the page's analysis mode, PvPoke-analysis page included."""
    for name in ('strat', 'pvpoke', 'same'):
        page = pages[name]
        data = _data(page)
        sels = {}
        for sid in ('oppiv-sel', 'bait-sel', 'energy-sel', 'policy-sel'):
            m = re.search(r'<select id="%s"[^>]*>(.*?)</select>' % sid,
                          page, re.S)
            if m:
                vals = re.findall(r'value="([^"]+)"( selected)?', m.group(1))
                sel = [v for v, s in vals if s]
                sels[sid] = ([v for v, _ in vals],
                             sel[0] if sel else vals[0][0])
        prog = 'var DATA = %s; var state = {oppIvMode: %s, movesetIdx: 0};\n' % (
            json.dumps({'tierDiff': data['tierDiff']}),
            json.dumps(_init_mode(page)))
        for sid, (vals, v) in sels.items():
            prog += '_els[%s] = new Sel(%s, %s);\n' % (
                json.dumps(sid), json.dumps(vals), json.dumps(v))
        prog += """playApplyStored();
function v(id, d) { return _els[id] ? _els[id].value : d; }
console.log(JSON.stringify(composeMode(v('oppiv-sel', 'pvpoke'), v('bait-sel', 'bait'),
  parseInt(v('energy-sel', '0')), v('policy-sel', parseModePolicy(state.oppIvMode)))));"""
        assert _node(prog) == R.analysis_page_mode(data, default='x'), name


def _js_fn(name):
    hits = re.findall(r'function %s\([^)]*\)\s*\{.*?\n\}' % name,
                      JS.read_text(), re.S)
    assert len(hits) == 1, name
    return hits[0]


@pytest.mark.node
def test_cluster_gate_and_methodology_follow_the_shown_mode():
    """Cluster labels are baked on the analysis mode, so they apply there
    (pre-fix: at DATA.oppIvModes[0], PvPoke play, on a strat page). The
    methodology names the shown opponent IVs by base and the shown play
    (pre-fix: 'rank1:nobait' read as PvPoke's default IVs, and every view
    said pvpoke_dp)."""
    prog = '\n'.join(_js_fn(f) for f in (
        '_mcLabelsApply', '_wbMcApplies', 'updateMethodology')) + """
var nIvs = 8, nO = 2, _out = {};
function oppFilterActive() { return false; }
var document = {getElementById: function(id) {
  return id === 'methodology' ? {set innerHTML(v) { _out.m = v; }} : null; }};
function meth(mode) { state.oppIvMode = mode; updateMethodology(); return _out.m; }
var DATA = {oppIvModes: ['pvpoke', 'pvpoke:pogodives'], analysisMode: 'pvpoke:pogodives'};
var state = {movesetIdx: 0, oppIvMode: 'pvpoke:pogodives'};
var r = [_mcLabelsApply(), _wbMcApplies({mi: 0, mode: 'pvpoke:pogodives'}, {})];
state.oppIvMode = 'pvpoke';
r.push(_mcLabelsApply(), _wbMcApplies({mi: 0, mode: 'pvpoke'}, {}));
DATA = {oppIvModes: ['pvpoke', 'rank1']};
r.push(_mcLabelsApply());
r.push(meth('rank1:nobait'), meth('pvpoke:pogodives'), meth('pvpoke'));
console.log(JSON.stringify(r));"""
    res = subprocess.run(['node', '-e', _js_source() + '\n' + prog],
                         capture_output=True, text=True, check=True)
    r = json.loads(res.stdout)
    assert r[:5] == [True, True, False, False, True]
    m_rank1, m_strat, m_pv = r[5:]
    assert 'stat-product rank 1 IVs' in m_rank1
    assert 'PoGoDives strategy' in m_strat and 'pvpoke_dp' not in m_strat
    assert 'using the pvpoke_dp policy' in m_pv and 'PvPoke\'s default IVs' in m_pv


# ---------------------------------------------------------------------------
# The real engine, booted on the rendered pages (tests/dive_boot.js)
# ---------------------------------------------------------------------------
# The node tests above run single functions; these boot each page's whole
# inlined engine under a stub DOM, so updateView, the boot sequence and the
# inline onchange's window.playChanged are what is tested.

BOOT_JS = ROOT / 'tests' / 'dive_boot.js'


def _boot(page, tmp_path, hash_='', stored='', actions=()):
    path = tmp_path / 'page.html'
    path.write_text(page)
    res = subprocess.run(['node', str(BOOT_JS), str(path), hash_, stored,
                          json.dumps(list(actions))],
                         capture_output=True, text=True, check=True,
                         timeout=60)
    out = json.loads(res.stdout)
    assert out['booted'] and out['errors'] == [], out['errors']
    for s in out['snaps']:
        assert 'error' not in s, s
    return out['snaps']


def _wins(grid, n_s, n_o):
    """Wins per IV over every scenario and opponent (score > 500)."""
    from gopvpsim.battle import WIN_RATING
    per = n_s * n_o
    return [sum(v > WIN_RATING for v in grid[i * per:(i + 1) * per])
            for i in range(len(grid) // per)]


@pytest.mark.render
@pytest.mark.node
def test_boot_opens_on_the_analysis_play_and_honors_the_readers_choice(
        pages, tmp_path):
    page = pages['strat']
    td = _data(page)['tierDiff']['0_pvpoke']
    want_marks = {oi: 'differs' if n else 'same under both'
                  for oi, n in enumerate(td['n'])}
    boot = _boot(page, tmp_path)[0]
    assert boot['mode'] == STRAT and boot['sels']['policy-sel'] == 'pogodives'
    # updatePlayNotes runs in updateView (pre-fix mutant without it: the
    # rows stay blank)
    assert {m[0]: m[1] for m in boot['marks']} == want_marks
    assert len(boot['marks']) == len(td['n'])
    assert 'differs' in want_marks.values()
    # playApplyStored runs at boot: the reader's stored choice and the URL
    # hash win over the page default (without it: STRAT both times)
    assert _boot(page, tmp_path, stored='pvpoke')[0]['mode'] == 'pvpoke'
    assert _boot(page, tmp_path, hash_='#play=pvpoke',
                 stored='pogodives')[0]['mode'] == 'pvpoke'
    # a malformed hash value does not kill the boot (pre-fix: URIError)
    assert _boot(page, tmp_path, hash_='#play=%')[0]['mode'] == STRAT
    # The header select's inline onchange calls the global playChanged
    # (the engine runs inside an async IIFE; the harness calls
    # window.playChanged and fails if it is not exported).
    snaps = _boot(page, tmp_path, actions=[
        {'set': 'policy-sel', 'to': 'pvpoke'},
        {'set': 'policy-sel', 'to': 'pogodives'}])
    assert [s['mode'] for s in snaps] == [STRAT, 'pvpoke', STRAT]
    assert snaps[1]['stored'] == 'pvpoke' and 'play=pvpoke' in snaps[1]['hash']
    assert snaps[2]['stored'] == 'pogodives'
    # Off the analysis play the note says the tiers stay as computed on it,
    # naming the play as the header line does (JS <-> PLAY_COMPUTED_ON).
    m = re.search(r'Tier colors and anchors stay as computed on (.*?)\.',
                  snaps[1]['note'])
    assert m and R.PLAY_COMPUTED_ON['pogodives'].startswith(m.group(1))
    assert 'Tier colors' not in snaps[2]['note']
    pv = _boot(pages['pvpoke'], tmp_path, actions=[
        {'set': 'policy-sel', 'to': 'pogodives'}])
    m = re.search(r'stay as computed on (.*?)\.', pv[1]['note'])
    assert m and R.PLAY_COMPUTED_ON['pvpoke'] == m.group(1)


@pytest.mark.render
@pytest.mark.node
def test_boot_without_a_play_select_stays_on_the_opening_play(pages,
                                                             tmp_path):
    """updateView composes the mode from the selects; with no Play select
    (identical tiers, or a strat-only page) it keeps the play the page
    opened on. Pre-fix fallback ('pvpoke'): the first updateView moved
    both pages to 'pvpoke', a grid the strat-only page does not have."""
    for name in ('same', 'stratonly'):
        page = pages[name]
        assert 'id="policy-sel"' not in page
        snaps = _boot(page, tmp_path, actions=[
            {'set': 'yaxis-sel', 'to': 'avgScore'},
            {'ev': 'getScores(0, state.oppIvMode) ? 1 : 0'}])
        assert [s['mode'] for s in snaps] == [STRAT] * 3, name
        assert snaps[2]['val'] == 1


@pytest.mark.render
@pytest.mark.node
def test_boot_wins_axes_read_the_shown_play(pages, tmp_path):
    """The wins y-axes, the per-shield baselines and the winsMirror
    matchups-kept count read the grid of the play shown. Moveset 2 of the
    fixture loses mirror wins on the strat, so the two grids' counts
    differ. Pre-fix (literal 'pvpoke' / 'rank1'): the strat play showed
    the PvPoke counts, and a strat-only page had no wins axis at all."""
    page = pages['strat']
    data = _data(page)
    assert data['tierDiff']['2_pvpoke']['mirrorDown']
    pv_key = "getScoreKey(2, 'pvpoke')"
    grids = ("[Array.from(getScores(2, 'pvpoke')), "
             "Array.from(getScores(2, '%s')), nS, nO]" % STRAT)
    # winsMirror reads the shown play's grid: with the PvPoke grid hidden
    # the strat play still counts (the pre-fix source gave NaN)
    hide_pv = ("(function() { var k = %s, s = SCORES[k]; SCORES[k] = undefined;"
               " state.yAxisMode = 'winsMirror'; var r = _computeMatchupsKept(0);"
               " state.yAxisMode = 'winsPvpoke'; SCORES[k] = s; return r; })()"
               % pv_key)
    snaps = _boot(page, tmp_path, actions=[
        {'set': 'moveset-sel', 'to': '2'},
        {'set': 'yaxis-sel', 'to': 'winsPvpoke'},
        {'ev': grids},
        {'ev': 'computeYValues(2)'},
        {'ev': "(_perShieldCacheKey = null, _ensurePerShieldBaselines(2),"
               " _perShieldCacheKey)"},
        {'ev': hide_pv},
        {'set': 'policy-sel', 'to': 'pvpoke'},
        {'ev': 'computeYValues(2)'},
        {'ev': "(_perShieldCacheKey = null, _ensurePerShieldBaselines(2),"
               " _perShieldCacheKey)"}])
    pv_grid, st_grid, n_s, n_o = snaps[3]['val']
    pv_wins, st_wins = _wins(pv_grid, n_s, n_o), _wins(st_grid, n_s, n_o)
    assert pv_wins != st_wins
    assert snaps[4]['mode'] == STRAT and snaps[4]['val'] == st_wins
    assert snaps[5]['val'].startswith('2|%s|' % STRAT)
    assert isinstance(snaps[6]['val'], (int, float))
    assert snaps[8]['mode'] == 'pvpoke' and snaps[8]['val'] == pv_wins
    assert snaps[9]['val'].startswith('2|pvpoke|')
    # A strat-only page offers the wins axis (pre-fix gate: 'pvpoke' in
    # opp_iv_modes, so only 'avgScore') and counts its own grid.
    only = pages['stratonly']
    ids = [y['id'] for y in _data(only)['yAxisModes']]
    assert 'winsPvpoke' in ids
    so = _boot(only, tmp_path, actions=[
        {'set': 'yaxis-sel', 'to': 'winsPvpoke'},
        {'ev': "[Array.from(getScores(0, '%s')), Array.from(computeYValues(0))]"
               % STRAT}])
    grid, y = so[2]['val']
    assert so[2]['yAxisMode'] == 'winsPvpoke'
    assert y == _wins(grid, n_s, n_o) and max(y) > 0
