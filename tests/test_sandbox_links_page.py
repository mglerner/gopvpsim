"""Page link logic for PvPoke sandbox links (PLAN2 4.2 / X3).

A page with ``DATA.sandbox`` (X2) gets ``scripts/deep_dive_sandbox.js``
inside its engine: a compare-panel cell links to the PvPoke sandbox replay
of our battle when the strat is shown and the bake verified a script for
the cell; otherwise the plain battle link, labeled as PvPoke's line when
the tiers differ there. Pages without ``DATA.sandbox`` do not carry the
file (byte-identical to the render before X3).

Pre-fix values (the commit before X3, 19f59bf): every cell, scripted or
not, linked the plain battle URL (``https://pvpoke.com/battle/...``, no
``sandbox/`` segment, no title); ``DATA.sandbox`` had no ``e0``.

The URL the page builds must equal the one ``pvpoke_sandbox.sandbox_url``
built and verified for the same cell: a fast node test on a hand-built
page (every branch, energy lead, @51) and a render test over every entry of
a real fixture page's ``DATA.sandbox``. Node tests skip without node.
"""
import copy
import json
import re
import subprocess
from pathlib import Path

import pytest

from tests.conftest import load_deep_dive

dd = load_deep_dive()                       # puts scripts/ on sys.path
import deep_dive_rendering as R               # noqa: E402
import pvpoke_sandbox as S                    # noqa: E402
from deep_dive_lib import sandbox_cells as X  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ENGINE_JS = ROOT / 'scripts' / 'deep_dive_engine.js'
SANDBOX_JS = ROOT / 'scripts' / 'deep_dive_sandbox.js'
BOOT_JS = ROOT / 'tests' / 'dive_boot.js'
SANDBOX_TITLE = 'Our line, replayed on PvPoke'
DIFFERS_TITLE = "PvPoke's line (ours differs here)"


def _sp_ranks(state):
    return [dd.sp_rank_array(md['meta']) for md in state['moveset_data']]


def _build_with_urls(state, monkeypatch):
    """``sandbox_cells.build`` with the node batch faked (every URL
    'verifies'), plus ``{(strat key, iv, cell): url}``: the exact URL the
    builder handed the verifier for each cell it kept."""
    seen = {'last': None}
    urls = {}
    real_put = X._put
    monkeypatch.setattr(S, 'verify_urls',
                        lambda us, **k: [{'url': u} for u in us])

    def mismatches(rep, *a):
        seen['last'] = rep['url']
        return []

    def put(tree, key, iv, cell, value):
        if seen['last'] is not None:
            urls[(key, int(iv), int(cell))] = seen['last']
            seen['last'] = None
        real_put(tree, key, iv, cell, value)

    monkeypatch.setattr(S, 'replay_mismatches', mismatches)
    monkeypatch.setattr(X, '_put', put)
    sb = X.build(state, _sp_ranks(state), commit='test')
    # An @51 cell whose battle repeats its L50 twin's is copied, not
    # re-verified (sandbox_cells.build): the twin's URL is the verified one.
    for k, iv, c, _a in _entries(sb['acts']):
        if (k, iv, c) not in urls and k.endswith(R.SCORE_KEY_L51_SUFFIX):
            urls[(k, iv, c)] = urls[(k[:-len(R.SCORE_KEY_L51_SUFFIX)], iv, c)]
    return sb, urls


def _entries(tree):
    return [(k, int(iv), int(c), v) for k, by in tree.items()
            for iv, cells in by.items() for c, v in cells.items()]


# ---------------------------------------------------------------------------
# Python: the start energy the page carries is the one the builder verified
# ---------------------------------------------------------------------------

def test_page_start_energy_is_the_verified_url_pair(both_tier_axes_state,
                                                    monkeypatch):
    """Every energy-lead link the builder verified carries
    ``9999-9999/<e>-0``; ``page_start_energy`` gives that ``e`` for its
    key, and no key without a lead (pre-fix: no such field, so a page
    could not rebuild the pair)."""
    st = copy.deepcopy(both_tier_axes_state)
    sb, urls = _build_with_urls(st, monkeypatch)
    e0 = X.page_start_energy(sb['acts'], st['moveset_data'])
    n = 0
    for (sk, _iv, _c), url in urls.items():
        m = re.search(r'/9999-9999/(\d+)-0/', url)
        if R.parse_energy(X._split_key(sk)[1]):
            assert m and int(m.group(1)) == e0[sk] > 0, (sk, url)
            n += 1
        else:
            assert not m and sk not in e0
    assert n >= 20


def test_page_without_sandbox_does_not_carry_the_link_js(both_tier_state,
                                                         tmp_path):
    """The link rule ships only with DATA.sandbox (pages without it keep
    their bytes); positive control: the same page with a payload has it."""
    marker = 'function sandboxCellLink('
    assert marker in SANDBOX_JS.read_text()
    pages = {}
    for name, sb in (('plain', None), ('sb', {
            'v': 1, 'pvpoke': 'test', 'ivs': [0], 'ivsByMoveset': {0: [0]},
            'acts': {f'0_{R.compose_mode("pvpoke", "bait", 0, "pogodives")}':
                     {'0': {'0': '0'}}}, 'none': {}})):
        st = copy.deepcopy(both_tier_state)
        st['html_path'] = str(tmp_path / f'{name}.html')
        st['split_movesets'] = False
        st['card_path'] = None
        st.pop('replay_blob_path', None)
        if sb:
            st['sandbox'] = sb
        dd.render_dive_html(st)
        pages[name] = (tmp_path / f'{name}.html').read_text()
    assert marker not in pages['plain'] and '"sandbox"' not in pages['plain']
    assert pages['sb'].count(marker) == 1


# ---------------------------------------------------------------------------
# Node, fast: a hand-built page through the real engine helpers
# ---------------------------------------------------------------------------

_ENGINE_FUNCS = ('getScoreKeyAt', 'atL51View', 'parseModeBase',
                 'parseModeBait', 'parseModeEnergy', 'parseModePolicy',
                 'composeMode')


def _engine_src():
    text = ENGINE_JS.read_text()
    out = []
    for fn in _ENGINE_FUNCS:
        hits = re.findall(r'function %s\([^)]*\)\s*\{.*?\n\}' % fn, text, re.S)
        assert len(hits) == 1, fn
        out.append(hits[0])
    for var in ('SCORE_KEY_SEP', 'SCORE_KEY_L51'):
        m = re.search(r"var %s = '[^']*';" % var, text)
        assert m, var
        out.append(m.group(0))
    m = re.search(r"window\.cmpBattleUrl = function.*?\n\};", text, re.S)
    assert m
    out.append(m.group(0))
    return '\n'.join(out)


def _node(program):
    res = subprocess.run(['node', '-e', program], capture_output=True,
                         text=True, check=True, timeout=60)
    return json.loads(res.stdout)


STRAT = R.compose_mode('pvpoke', 'bait', 0, 'pogodives')
STRAT_E2 = R.compose_mode('pvpoke', 'bait', 2, 'pogodives')
PV_E2 = R.compose_mode('pvpoke', 'bait', 2, 'pvpoke')
ACT = '15.100000-27.110000'

# One opponent, two scenarios ((1,1), (0,2)), two spreads. Spread 0 is
# named: cell 0 scripted, cell 1 differs with a refusal code. Spread 1 is
# not named: cell 0 differs, cell 1 equal.
_FAKE = {
    'cpCap': 1500, 'nScenarios': 2, 'nOpponents': 1,
    'scenarios': [[1, 1], [0, 2]],
    'ivLv': [21.5, 22], 'ivL51': {'ivLv': [22.5, 23]},
    'focalLink': {'id': 'malamar'},
    'oppLinks': [{'id': 'azumarill', 'moves': 'BUBBLE-ICE_BEAM-PLAY_ROUGH',
                  'byMode': {m: {'lvl': 40, 'ivs': [1, 15, 15]}
                             for m in ('pvpoke', STRAT, PV_E2, STRAT_E2)}}],
    'movesets': [{'fast': 'PSYCHO_CUT',
                  'charged': ['SUPER_POWER', 'FOUL_PLAY']}],
    'sandbox': {'v': 1, 'pvpoke': 'test', 'ivs': [0],
                'acts': {f'0_{STRAT}': {'0': {'0': ACT}},
                         f'0_{STRAT}@51': {'0': {'0': ACT}},
                         f'0_{STRAT_E2}': {'0': {'0': ACT}}},
                'none': {f'0_{STRAT}': {'0': {'1': 'v'}}},
                'e0': {f'0_{STRAT_E2}': 8}},
}
_GRID_PV, _GRID_ST = [600, 400, 300, 700], [650, 300, 200, 700]
_FAKE_SCORES = {f'0_{m}{s}': g for m, g in (('pvpoke', _GRID_PV),
                                              (STRAT, _GRID_ST),
                                              (PV_E2, _GRID_PV),
                                              (STRAT_E2, _GRID_ST))
                for s in ('', '@51')}


def _fake_program(calls):
    return ('var window = {};\n' + _engine_src() + '\n'
            + 'var DATA = %s;\nvar SCORES = %s;\n' % (
                json.dumps(_FAKE), json.dumps(_FAKE_SCORES))
            + "var state = {movesetIdx: 0, levelMode: '50', oppIvMode: 'pvpoke'};\n"
            + _cmp_esc_src() + '\n'
            + "var cmpCellLink = null;\n"
            + SANDBOX_JS.read_text() + '\nvar out = [];\n' + calls
            + '\nconsole.log(JSON.stringify(out));')


def _cmp_esc_src():
    text = (ROOT / 'scripts' / 'cmp_panels.js').read_text()
    m = re.search(r'function cmpEsc\([^)]*\)\s*\{.*?\n\}', text, re.S)
    assert m
    return m.group(0)


def _plain_of(sandbox_url):
    """The plain battle URL a sandbox URL extends: no ``sandbox/``, no
    actions, no hp/energy pair."""
    u = sandbox_url.replace('/battle/sandbox/', '/battle/')
    u = u[:u.rstrip('/').rfind('/') + 1]
    return re.sub(r'9999-9999/\d+-0/$', '', u)


def _py_url(level, ivs, shields, energy=0):
    focal = S.PokeSpec('malamar', 'PSYCHO_CUT', ['SUPER_POWER', 'FOUL_PLAY'],
                       ivs=ivs, level=level)
    opp = S.PokeSpec('azumarill', 'BUBBLE', ['ICE_BEAM', 'PLAY_ROUGH'],
                     ivs=(1, 15, 15), level=40)
    if energy:        # as sandbox_cells.build sets an energy lead
        focal.start_hp, focal.start_energy = 'full', energy
        opp.start_hp, opp.start_energy = 'full', 0
    return S.sandbox_url(1500, focal, opp, shields, ACT, move_ids=True)


@pytest.mark.node
def test_four_way_rule_and_python_parity_in_node():
    calls = r"""
function go(mode, lvl, oi, si, iv) {
  state.oppIvMode = mode; state.levelMode = lvl;
  var b = {a: 0, d: 15, s: 15, iv: iv};
  out.push([window.cmpBattleUrl(oi, si, b), cmpCellLink(oi, si, b, 'X')]);
}
go('%(S)s', '50', 0, 0, 0);    // scripted
go('%(S)s', '51', 0, 0, 0);    // scripted, @51
go('%(SE)s', '50', 0, 0, 0);   // scripted, energy lead
go('%(S)s', '50', 0, 1, 0);    // refusal code
go('%(S)s', '50', 0, 0, 1);    // differs, spread not named
go('%(S)s', '50', 0, 1, 1);    // equal
go('pvpoke', '50', 0, 0, 0);   // PvPoke play
""" % {'S': STRAT, 'SE': STRAT_E2}
    got = _node(_fake_program(calls))
    plain = got[6][0]
    assert plain.startswith('https://pvpoke.com/battle/1500/')
    assert got[0][0] == _py_url(21.5, (0, 15, 15), (1, 1))
    assert got[1][0] == _py_url(22.5, (0, 15, 15), (1, 1))
    assert got[2][0] == _py_url(21.5, (0, 15, 15), (1, 1), energy=8)
    assert '/9999-9999/8-0/' + ACT + '/' in got[2][0]
    for i in (0, 1, 2):
        assert f'title="{SANDBOX_TITLE}"' in got[i][1]
        assert f'href="{got[i][0]}"' in got[i][1]
    # refusal / unnamed differing spread: plain link, labeled
    for i in (3, 4):
        assert '/sandbox/' not in got[i][0]
        assert got[i][0].startswith('https://pvpoke.com/battle/1500/')
        assert f'title="{DIFFERS_TITLE}"' in got[i][1]
    # equal cell and PvPoke play: plain link, no label
    for i in (5, 6):
        assert '/sandbox/' not in got[i][0] and 'title=' not in got[i][1]
    assert got[6][0] == _plain_of(got[0][0])


@pytest.mark.node
def test_energy_lead_without_e0_gets_no_sandbox_link():
    """A scripted energy-lead cell whose page lacks the start energy must
    not get a sandbox URL without the hp/energy pair (it would replay a
    cold start): plain link, labeled."""
    calls = r"""
delete DATA.sandbox.e0;
state.oppIvMode = '%s';
var b = {a: 0, d: 15, s: 15, iv: 0};
out.push([window.cmpBattleUrl(0, 0, b), cmpCellLink(0, 0, b, 'X')]);
""" % STRAT_E2
    url, html = _node(_fake_program(calls))[0]
    assert '/sandbox/' not in url and 'ours differs here' in html


# ---------------------------------------------------------------------------
# Node + render: every entry of a real fixture page's DATA.sandbox
# ---------------------------------------------------------------------------

def _dive_data(html):
    m = re.search(r'\bDATA\s*=\s*\{', html)
    data, _ = json.JSONDecoder().raw_decode(html, m.end() - 1)
    return data


@pytest.mark.node
@pytest.mark.local_artifacts
def test_rendered_page_urls_equal_the_builders(both_tier_axes_state,
                                               tmp_path, monkeypatch):
    """Booted page (tests/dive_boot.js) of the axes fixture: for every
    ``acts`` entry the page's cmpBattleUrl equals the URL the builder
    verified; every ``none`` entry gets no sandbox link; the PvPoke-play
    twin of a scripted cell gets the plain link."""
    st = copy.deepcopy(both_tier_axes_state)
    sb, urls = _build_with_urls(st, monkeypatch)
    # The fixture's scripts all verify (0 refusals): refuse one, as a
    # failed replay would, so the 'none' branch runs on the real page.
    k, iv, c, _a = _entries(sb['acts'])[0]
    del sb['acts'][k][str(iv)][str(c)]
    X._put(sb['none'], k, iv, c, 'v')
    st['sandbox'] = sb
    st['html_path'] = str(tmp_path / 'page.html')
    st['split_movesets'] = False
    st['card_path'] = None
    st.pop('replay_blob_path', None)
    dd.render_dive_html(st)
    page = (tmp_path / 'page.html').read_text()
    data = _dive_data(page)
    acts, none = _entries(data['sandbox']['acts']), _entries(
        data['sandbox']['none'])
    # MEASURED at X3: 911 scripted entries (455 on @51 keys, 32 energy-lead
    # keys with e0) over 2 movesets; floors below that.
    assert len(acts) >= 500 and len(none) >= 1
    assert sum(k.endswith('@51') for k, *_ in acts) >= 100
    assert len(data['sandbox'].get('e0', {})) >= 16
    probe = r"""(function() {
  var D = DATA, out = {acts: [], none: [], pv: []};
  function key(k) {
    var i = k.indexOf('_'), rest = k.substring(i + 1), l51 = /@51$/.test(rest);
    return {mi: +k.substring(0, i), mode: l51 ? rest.slice(0, -3) : rest, l51: l51};
  }
  function run(k, iv, cell) {
    var p = key(k);
    state.movesetIdx = p.mi; state.oppIvMode = p.mode;
    state.levelMode = p.l51 ? '51' : '50';
    var si = Math.floor(cell / D.nOpponents), oi = cell % D.nOpponents;
    var b = {a: D.ivA[iv], d: D.ivD[iv], s: D.ivS[iv], iv: iv};
    return [window.cmpBattleUrl(oi, si, b), cmpCellLink(oi, si, b, 'X')];
  }
  ['acts', 'none'].forEach(function(t) {
    Object.keys(D.sandbox[t]).forEach(function(k) {
      Object.keys(D.sandbox[t][k]).forEach(function(iv) {
        Object.keys(D.sandbox[t][k][iv]).forEach(function(c) {
          var r = run(k, +iv, +c);
          out[t].push([k, +iv, +c, r[0], r[1]]);
          if (t === 'acts') {
            var pk = k.replace(':pogodives', '');
            out.pv.push([k, +iv, +c].concat(run(pk, +iv, +c)));
          }
        });
      });
    });
  });
  return JSON.stringify(out);
})()"""
    path = tmp_path / 'boot.html'
    path.write_text(page)
    res = subprocess.run(['node', str(BOOT_JS), str(path), '', '',
                          json.dumps([{'ev': probe}])],
                         capture_output=True, text=True, check=True,
                         timeout=120)
    boot = json.loads(res.stdout)
    assert boot['booted'] and boot['errors'] == [], boot['errors']
    got = json.loads(boot['snaps'][1]['val'])
    assert len(got['acts']) == len(acts) and len(got['none']) == len(none)
    for k, iv, c, url, html in got['acts']:
        assert url == urls[(k, iv, c)], (k, iv, c)
        assert f'title="{SANDBOX_TITLE}"' in html
    for k, iv, c, url, html in got['none']:
        assert url.startswith('https://pvpoke.com/battle/')
        assert '/sandbox/' not in url and f'title="{DIFFERS_TITLE}"' in html
    for k, iv, c, url, html in got['pv']:
        assert '/sandbox/' not in url and 'title=' not in html
        assert url == _plain_of(urls[(k, iv, c)])
