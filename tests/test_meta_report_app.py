"""The meta-report page as a whole: the built index.html driven under node
through a fake DOM (tests/meta_report_fakedom.js), and the builder.

What is pinned:

* the controller (scripts/meta_report_app.js) on a page built from a
  two-species synthetic export: the first paint comes from the CORE files
  alone (cmp + damage, no report yet), the report paints second, no SCORES
  file loads until "Show exact scores" (then exactly one); matrix tap ->
  pair=; header tap -> mode=mine&mon=; typeahead Enter; swap mirrors the
  shield cell; the setting switch rewrites setting=, tile 3 and the matrix
  labels; the hist toggle; the "?" popover and Escape; matrix arrow keys;
  Enter on an SVG row; the localStorage restore
  button; old hash links; invalid view keys; the meta picker; a sprite
  that fails to load;
* every view state survives a reload from its own URL;
* the builder: sprite staging from a local cache (hit, -home hit, miss;
  the no-Pillow fallback);
* public text: every JS string literal of four or more words is listed in
  tests/data/meta_report_strings.txt (a new sentence is a reviewed diff),
  no British spellings, no stubs or debugging left in the page sources, no
  code of the replaced UI.
"""
import copy
import gzip
import json
import pickle
import re
import subprocess

import pytest

from tests.conftest import REPO_ROOT, strip_js
from tests.test_meta_report_js import (BP, ME, _random_ivs, _threshold_scores,
                                       _write_blob, make_state)

SCRIPTS = REPO_ROOT / 'scripts'
FAKEDOM = REPO_ROOT / 'tests' / 'meta_report_fakedom.js'
STRINGS = REPO_ROOT / 'tests' / 'data' / 'meta_report_strings.txt'
PAGE_JS = BP.SCRIPT_FILES
PAGE_CSS = BP.CSS_FILES

META_TOML = ('id = "test-meta"\ntitle = "Test meta"\nleague = "great"\nsource = "a test source"\n'
             '[[entries]]\nspecies = "Azumarill"\n[[entries]]\nspecies = "Registeel"\n')


# ---------------------------------------------------------------- fixtures

@pytest.fixture(scope='module')
def two_species_export(tmp_path_factory):
    """Azumarill and Registeel, each a focal (300 spreads incl. 5/10/12) with
    threshold-shaped scores, so every view has something to draw."""
    from gopvpsim import pokemon as P
    d = tmp_path_factory.mktemp('export2')
    out = d / 'out'
    ivs = [iv for iv in _random_ivs(300, 7) if iv != (5, 10, 12)] + [(5, 10, 12)]
    core = ME.read_core(ME.build_core(make_state(ivs=ivs), 0))
    ME.export_blob(_write_blob(d, make_state(ivs=ivs, scores=_threshold_scores(core, 0, 1))), out)
    ix = {(e['atk_iv'], e['def_iv'], e['sta_iv']): e for e in P.iv_rank('Registeel', league='great')}
    st = make_state(ivs=ivs)
    st['species'] = 'Registeel'
    md = st['moveset_data'][0]
    md['label'] = 'LOCK_ON / FLASH_CANNON, ZAP_CANNON'
    md['meta'] = [[a, b, h, ix[(a, b, h)]['level'], ix[(a, b, h)]['cp'], ix[(a, b, h)]['atk'],
                   ix[(a, b, h)]['def_'], ix[(a, b, h)]['hp']] for a, b, h in ivs]
    md['scores'] = _threshold_scores(ME.read_core(ME.build_core(st, 0)), 3, 4)
    blob = d / '20261206_000000_Registeel_great.replay.pkl.gz'
    with gzip.open(blob, 'wb') as f:
        pickle.dump(st, f)
    ME.export_blob(blob, out)
    ME.write_manifest(out)
    return out


def _png(path, size=(256, 256)):
    from PIL import Image
    Image.new('RGBA', size, (200, 60, 60, 255)).save(path)


@pytest.fixture(scope='module')
def built_page(two_species_export, tmp_path_factory):
    d = tmp_path_factory.mktemp('site')
    metas = d / 'metas'
    metas.mkdir()
    (metas / 'test-meta.toml').write_text(META_TOML)
    cache = d / 'sprite_cache'          # Azumarill staged; Registeel has no sprite (letters)
    cache.mkdir()
    _png(cache / 'azumarill.png')
    page, _ = BP.build(d / 'meta', data_dir=two_species_export, metas_dir=metas, sprite_cache=cache)
    return page


HARNESS = r"""
const F = require(process.argv[2]);
const fs = require('fs');
const job = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const txt = el => (el ? el.textContent.replace(/\s+/g, ' ').trim() : null);
function load(search, extra) {
  const P = F.loadPage(job.page, Object.assign({ search, dataDir: job.data }, extra || {}));
  P.main = P.doc.getElementById('meta-report');
  P.head = P.doc.getElementById('meta-head');
  P.status = P.doc.getElementById('meta-status');
  P.pop = P.doc.getElementById('meta-pop');
  P.q = s => P.doc.querySelector(s);
  P.qa = s => P.doc.querySelectorAll(s);
  P.click = sel => { const el = typeof sel === 'string' ? P.q(sel) : sel; if (!el) throw new Error('no ' + sel); P.doc.dispatch('click', el); };
  P.key = (sel, key) => { const el = typeof sel === 'string' ? P.q(sel) : sel; if (!el) throw new Error('no ' + sel); return P.doc.dispatch('keydown', el, { key }); };
  P.url = () => P.win.location.search + P.win.location.hash;
  P.scores = () => P.fetched.filter(f => f.includes('.scores.'));
  P.report = () => P.until(() => P.main.innerHTML.includes('id="findings"'), 'the report');
  P.focus = () => { const a = P.doc.activeElement; return a ? a.outerHTML.slice(0, a.outerHTML.indexOf('>') + 1) : null; };
  P.state = () => ({ url: P.url(), pair: !!P.q('#pair'), pair_h: txt(P.q('#pair-h')), mine: !!P.q('#meta-report [data-action="add-ivs"]'),
    chooser: P.qa('#meta-report .mine-tile').length,
    copies: P.qa('[data-action="remove-copy"]').length,
    hist_all: (P.q('[data-hist="all"]') || { getAttribute: () => null }).getAttribute('aria-checked'),
    setting: (P.q('[data-setting="rank1"]') || { getAttribute: () => null }).getAttribute('aria-pressed'),
    cell: (P.q('.pc-scell[aria-pressed="true"]') || { getAttribute: () => null }).getAttribute('data-cell') });
  return P;
}
async function controller() {
  const out = {};
  // ---- load: CORE paint first, then the report
  const P = load('?meta=test-meta');
  const paints = [];
  const desc = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(P.main), 'innerHTML');
  Object.defineProperty(P.main, 'innerHTML', { get() { return desc.get.call(this); },
    set(v) { paints.push({ mx: v.includes('class="mx"'), findings: v.includes('id="findings"'), scores: P.scores().length });
      desc.set.call(this, v); } });
  await P.report();
  out.paints = paints;
  out.fetched_at_report = P.fetched.slice();
  out.url0 = P.url();
  out.picker_hidden = P.q('#meta-app').hidden;
  out.tiles0 = P.qa('#meta-report .htile').map(txt);
  out.labels0 = P.qa('table.mx [data-pair]').map(e => e.getAttribute('aria-label'));
  out.sprites = P.qa('img').map(i => i.getAttribute('src'));
  out.letters = P.qa('.spr-fb').map(txt);
  // ---- a sprite that fails to load becomes letters
  const nImg = P.qa('img').length;
  P.doc.dispatch('error', P.q('img'));
  out.after_error = { imgs: P.qa('img').length, before: nImg };
  // ---- matrix keyboard: roving tabindex
  const c00 = P.q('table.mx [data-pair="0,0"]');
  c00.focus();
  P.key(c00, 'ArrowRight');
  out.arrow = { focus: P.doc.activeElement.getAttribute('data-pair'), tab01: P.q('table.mx [data-pair="0,1"]').getAttribute('tabindex'),
    tab00: P.q('table.mx [data-pair="0,0"]').getAttribute('tabindex'), url: P.url() };
  // ---- setting switch (landing): URL, tile 3, matrix labels
  P.click('[data-setting="rank1"]');
  out.setting = P.state();
  out.tiles1 = P.qa('#meta-report .htile').map(txt);
  out.labels1 = P.qa('table.mx [data-pair]').map(e => e.getAttribute('aria-label'));
  // ---- matrix tap -> pair
  P.click('table.mx [data-pair="0,1"]');
  out.tap = P.state();
  out.card_live = P.q('#pair').getAttribute('aria-live');
  // ---- shield cell, then swap mirrors it
  P.click('.pc-scell[data-cell="0v1"]');
  out.cell = P.state();
  P.click('[data-action="swap"]');
  out.swap = P.state();
  // ---- hist toggle
  P.click('[data-hist="top"]');
  out.hist = P.state();
  // ---- a chart column: its readout; the quotable line's Copy button: the clipboard and "Copied"
  const hit = P.qa('#pair .pc-hit')[1];
  P.click(hit);
  out.bin = { want: hit.getAttribute('data-readout'), got: txt(P.q('#pair .pc-readout')) };
  // ---- an IV-rule row of the pair card: a real button, so Enter (a button's click) opens its scenario
  const rr = P.q('#pair table.pc-thr .rowlink');
  out.rule_row = rr ? { tag: rr.tagName, cell: rr.getAttribute('data-cell') } : null;
  if (rr) { P.click(rr); out.rule_row.url = P.url(); out.rule_row.sel = P.state().cell; }
  // ---- the "?" popover: opens, Escape closes it and returns focus
  const g = P.q('#meta-report [data-action="gloss"]');
  g.focus();
  P.click(g);
  out.gloss_open = { hidden: P.pop.hidden, text: txt(P.pop), focus: P.focus() };
  P.key(P.doc.activeElement, 'Escape');
  out.gloss_closed = { hidden: P.pop.hidden, focus_back: P.doc.activeElement === g || P.doc.activeElement.getAttribute('data-gloss') === g.getAttribute('data-gloss') };
  // ---- clear, then the typeahead: typing lists options, Enter applies
  P.click('[data-action="clear"]');
  out.clear = P.state();
  const ta = P.q('#ta-input');
  ta.value = 'reg';
  P.doc.dispatch('input', ta);
  out.ta_list = P.qa('#ta-list li').map(txt);
  ta.value = 'registeel azu';
  P.key(ta, 'Enter');
  out.ta_enter = P.state();
  // ---- an SVG ladder row: Enter focuses that Pokemon (slot A)
  P.click('[data-action="clear"]');
  P.key('g[role="button"][data-focus="1"]', 'Enter');
  out.ladder_enter = P.state();
  // ---- header tap -> My Pokemon
  P.click('table.mx [data-mon="1"]');
  out.mine = P.state();
  P.q('#mine-iv-in').value = '5-10-12, 15-15-15, 16-0-0';
  P.click('[data-action="add-ivs"]');
  out.mine_add = Object.assign(P.state(), { storage: P.store['pogo-meta-ivs'] || null, focus: P.focus(),
    error: txt(P.q('#meta-report .mine-err, #meta-report [role="alert"]')) });
  const urlMine = P.url();
  // ---- exact scores: exactly one SCORES file, then the table
  const before = P.scores().length;
  P.click('[data-action="exact-scores"]');
  await P.until(() => P.scores().length > before && !P.main.innerHTML.includes('aria-busy="true"'), 'exact scores');
  await P.sleep(20);
  out.exact = { before, after: P.scores(), busy: P.main.innerHTML.includes('aria-busy') };
  // ---- the meta picker: hidden with a report, "Change meta" shows it; an edit makes a custom meta
  P.click('[data-action="change-meta"]');
  out.picker_open = { hidden: P.q('#meta-app').hidden, select: !!P.q('#meta-app #pick-meta') };
  const ids = P.qa('#meta-app .mon-id');
  ids[0].value = 'registeel';
  P.doc.dispatch('change', ids[0]);
  out.custom_url = P.url();
  await P.until(() => P.main.innerHTML.includes('id="findings"') && P.url().includes('mons='), 'the custom meta');
  out.custom = { url: P.url(), select: P.q('#pick-meta') ? P.q('#pick-meta').value : null };
  // ---- reloads: each URL gives back the same state
  out.reload = {};
  for (const [k, u] of [['pair', out.hist.url], ['mine', urlMine]]) {
    const R = load(u, { storage: P.store });
    await R.report();
    await R.sleep(10);
    out.reload[k] = R.state();
  }
  // ---- the localStorage restore button (no ivs in the URL)
  const R = load('?meta=test-meta&mon=registeel', { storage: P.store });
  await R.report();
  out.restore_btn = txt(R.q('[data-action="restore-ivs"]'));
  R.click('[data-action="restore-ivs"]');
  out.restored = R.state();
  // ---- old hash links and invalid view keys
  const H = load('?meta=test-meta', { hash: '#f0-o1' });
  await H.report();
  out.old_hash = H.url();
  const E = load('?meta=test-meta&pair=bogus&cell=9v9&ivs=1-2-3');
  await E.report();
  out.errors = { url: E.url(), status: txt(E.status) };
  // ---- a bare address opens the first named meta, not an empty picker
  const B0 = load('');
  await B0.report();
  out.bare = { title: txt(B0.q('.mh-title')), matrix: B0.qa('table.mx [data-pair]').length };
  // ---- a matrix click pins the pair and keeps the focus on the cell; a second click releases it
  const PN = load('?meta=test-meta');
  await PN.report();
  const mc = PN.q('table.mx [data-pair="0,1"]');
  // hover: the side panel previews the pair and the ladder moves under the matrix; leaving the matrix undoes both
  const side0 = PN.q('#pp-side').innerHTML.includes('class="lad"');
  PN.doc.dispatch('mouseover', mc);
  out.hover = { side0, url: PN.url(), preview: PN.q('#pp-side').innerHTML.includes('pp-preview'), card: !!PN.q('#pp-side #pair'),
    ladder: PN.q('#pp-ladder').innerHTML.includes('class="lad"'), side_ladder: PN.q('#pp-side').innerHTML.includes('class="lad"') };
  PN.doc.dispatch('mouseout', mc, { relatedTarget: PN.doc.body });
  out.hover_out = { card: !!PN.q('#pp-side #pair'), ladder: PN.q('#pp-ladder').innerHTML.includes('class="lad"'),
    side_ladder: PN.q('#pp-side').innerHTML.includes('class="lad"') };
  mc.focus();
  PN.click(mc);
  const fa = PN.doc.activeElement;
  out.pin = { url: PN.url(), in_matrix: !!fa.closest('.mx'), pair: fa.getAttribute('data-pair'),
    others: PN.qa('[data-pair="0,1"]').length, head_tiles: PN.qa('#meta-head .htile').length };
  PN.click('table.mx [data-pair="0,1"]');
  out.unpin = { url: PN.url(), tiles: PN.qa('#meta-report .htile').length };
  const M = load('?meta=test-meta', { hash: '#focal-1' });
  await M.report();
  out.old_focal = M.url();
  // ---- an old section anchor scrolls to that section, then leaves the URL
  const S = load('?meta=test-meta', { hash: '#how-to-read' });
  await S.report();
  out.old_section = { url: S.url(), scrolled: S.doc.scrolled.map(e => e.getAttribute('id')) };
  // ---- Remove drops a copy from the URL and from localStorage
  // (copy B is a spread of this export, so it has a Compare button)
  const X = load(urlMine.replace('15-15-15', job.present), { storage: P.store });
  await X.report();
  const byCopy = (Q, act, k) => Q.qa(`[data-action="${act}"]`).find(b => b.getAttribute('data-copy') === k);
  // ---- compare, the ruler zoom and a ruler marker's readout
  X.click(byCopy(X, 'compare', 'B'));
  out.compare = { url: X.url(), cmp_card: X.qa('.mine-card.is-cmp').map(c => c.getAttribute('data-copy')).join(','),
    lists: X.qa('#meta-report .mine-col h4').map(txt) };
  X.click(X.qa('[data-action="zoom"]').find(b => b.getAttribute('data-zoom') === 'all'));
  out.zoom = X.qa('[data-action="zoom"]').map(b => [b.getAttribute('data-zoom'), b.getAttribute('aria-pressed')]);
  const ro0 = txt(X.q('.rl-readout'));
  X.click(X.q('.rl-head'));
  out.marker = { before: ro0, after: txt(X.q('.rl-readout')) };
  X.click(byCopy(X, 'remove-copy', 'B'));
  out.removed = { url: X.url(), copies: X.state().copies, storage: X.store['pogo-meta-ivs'] || null };
  out.pending_timers = 0;
  return out;
}
(async () => {
  let r;
  if (job.op === 'controller') r = await controller();
  else if (job.op === 'play') {
    // the play switch (PLAN2 P5) on a meta whose files carry both plays
    const pressed = Q => Q.qa('[data-play]').map(b => [b.getAttribute('data-play'), b.getAttribute('aria-pressed')]);
    const tiles = Q => Q.qa('#meta-report .htile').map(txt);
    const P = load('?meta=test-meta');
    await P.report();
    r = { open: { url: P.url(), buttons: pressed(P), store: P.store['pgd.play'] || null, tiles: tiles(P) } };
    P.click('[data-play="pvpoke"]');
    await P.until(() => pressed(P).some(x => x[0] === 'pvpoke' && x[1] === 'true'), 'the switch');
    await P.report();
    r.toggled = { url: P.url(), buttons: pressed(P), store: P.store['pgd.play'] || null, tiles: tiles(P) };
    const R = load('?meta=test-meta', { storage: P.store });          // a later visit keeps the choice
    await R.report();
    r.stored = { url: R.url(), buttons: pressed(R) };
    const H = load('?meta=test-meta', { hash: '#play=pvpoke' });       // the dive pages' link form
    await H.report();
    r.hash = { url: H.url(), buttons: pressed(H) };
    const U = load('?meta=test-meta&play=pogodives', { storage: { 'pgd.play': 'pvpoke' } });   // the address wins
    await U.report();
    r.query = { url: U.url(), buttons: pressed(U) };
  }
  else if (job.op === 'phone') {
    const P = load('?meta=test-meta&pair=azumarill,registeel', { width: 390 });
    await P.report();
    r = { state: P.state(), ladder_w: (P.q('svg.lad-svg') || { getAttribute: () => null }).getAttribute('width') };
  }
  process.stdout.write(JSON.stringify(r));
  process.exit(0);
})().catch(e => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack) })); process.exit(1); });
"""


@pytest.fixture(scope='module')
def drive(built_page, two_species_export, tmp_path_factory):
    d = tmp_path_factory.mktemp('appjs')
    h = d / 'harness.js'
    h.write_text(HARNESS)

    def run(op):
        jp = d / f'{op}.json'
        present = '-'.join(map(str, next(iv for iv in _random_ivs(300, 7) if iv != (5, 10, 12))))   # in the export
        jp.write_text(json.dumps({'op': op, 'page': str(built_page), 'data': str(built_page.parent / 'data'),
                                  'present': present}))
        res = subprocess.run(['node', str(h), str(FAKEDOM), str(jp)], capture_output=True, text=True, timeout=300)
        assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-3000:]
        return json.loads(res.stdout)
    return run


@pytest.fixture(scope='module')
def walk(drive):
    return drive('controller')


@pytest.fixture(scope='module')
def both_play_page(tmp_path_factory):
    """two_species_export's two focals, each also on the PoGoDives strat (a
    strat grid with flipped rows, so the plays' reports differ), analysed on
    the strat; and the built page over it."""
    from tests.test_meta_report_js import _with_strat
    from gopvpsim import pokemon as P
    d = tmp_path_factory.mktemp('export_both')
    out = d / 'out'
    ivs = [iv for iv in _random_ivs(300, 7) if iv != (5, 10, 12)] + [(5, 10, 12)]
    for k, (species, label) in enumerate((('Azumarill', None), ('Registeel', 'LOCK_ON / FLASH_CANNON, ZAP_CANNON'))):
        st = make_state(ivs=ivs)
        if label:
            ix = {(e['atk_iv'], e['def_iv'], e['sta_iv']): e for e in P.iv_rank(species, league='great')}
            st['species'] = species
            st['moveset_data'][0].update(label=label, meta=[
                [a, b, h, ix[(a, b, h)]['level'], ix[(a, b, h)]['cp'], ix[(a, b, h)]['atk'],
                 ix[(a, b, h)]['def_'], ix[(a, b, h)]['hp']] for a, b, h in ivs])
        core = ME.read_core(ME.build_core(st, 0))
        st['moveset_data'][0]['scores'] = _threshold_scores(core, 2 * k, 1 + k)
        _with_strat(st, _threshold_scores(core, 40, 5 + k))
        blob = d / f'20261206_000000_{species}_great.replay.pkl.gz'
        with gzip.open(blob, 'wb') as f:
            pickle.dump(st, f)
        ME.export_blob(blob, out)
    ME.write_manifest(out)
    site = d / 'site'
    (site / 'metas').mkdir(parents=True)
    (site / 'metas' / 'test-meta.toml').write_text(META_TOML)
    page, _ = BP.build(site / 'meta', data_dir=out, metas_dir=site / 'metas', sprite_cache=site / 'none')
    return page


@pytest.mark.node
def test_play_switch_opens_on_the_strat_remembers_and_recompiles(both_play_page, tmp_path):
    """PLAN2 P5 / 4.1: the Meta Explorer's play switch opens on the play the
    files were analysed on (the strat), and a choice goes to the address
    (play=), to the dive pages' storage key (pgd.play) and recompiles the
    report; a later visit, the dive pages' #play= and the address follow the
    dive pages' precedence. Pre-fix: no switch, and the strat modes made
    every robust row disappear."""
    h = tmp_path / 'harness.js'
    h.write_text(HARNESS)
    jp = tmp_path / 'job.json'
    jp.write_text(json.dumps({'op': 'play', 'page': str(both_play_page),
                              'data': str(both_play_page.parent / 'data'), 'present': '0-0-0'}))
    res = subprocess.run(['node', str(h), str(FAKEDOM), str(jp)], capture_output=True, text=True, timeout=300)
    assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-3000:]
    r = json.loads(res.stdout)
    strat, pv = [['pogodives', 'true'], ['pvpoke', 'false']], [['pogodives', 'false'], ['pvpoke', 'true']]
    assert r['open']['buttons'] == strat and r['open']['store'] is None and 'play=' not in r['open']['url']
    assert r['toggled']['buttons'] == pv and r['toggled']['store'] == 'pvpoke'
    assert 'play=pvpoke' in r['toggled']['url']
    assert r['open']['tiles'] and r['toggled']['tiles'] and r['open']['tiles'] != r['toggled']['tiles']
    assert r['stored']['buttons'] == pv
    assert r['hash']['buttons'] == pv and 'play=pvpoke' in r['hash']['url']
    assert r['query']['buttons'] == strat and 'play=pogodives' in r['query']['url']


# ------------------------------------------------------------- controller

@pytest.mark.node
def test_first_paint_needs_no_report_and_no_scores(walk):
    p = walk['paints']
    assert p and p[0]['mx'] and not p[0]['findings']                   # the onPairs paint
    k = next(i for i, x in enumerate(p) if x['findings'])                # the onReport paint
    assert k >= 1 and all(x['scores'] == 0 for x in p[:k + 1])
    assert [f for f in walk['fetched_at_report'] if '.scores.' in f] == []
    assert sum('.core.' in f for f in walk['fetched_at_report']) == 2
    assert walk['url0'] == '?meta=test-meta' and walk['picker_hidden'] is True
    assert len(walk['tiles0']) == 4 and len(walk['labels0']) == 4


@pytest.mark.node
def test_sprites_and_their_fallback(walk):
    assert set(walk['sprites']) == {'sprites/azumarill.png'}           # Registeel: no cached sprite
    assert 'Reg' in walk['letters'] and 'Azu' not in walk['letters']
    e = walk['after_error']
    assert e['imgs'] == e['before'] - 1


@pytest.mark.node
def test_matrix_keys_tap_cell_and_swap(walk):
    assert walk['arrow'] == {'focus': '0,1', 'tab01': '0', 'tab00': '-1', 'url': '?meta=test-meta'}
    assert walk['tap']['url'] == '?meta=test-meta&pair=azumarill,registeel&setting=rank1' and walk['tap']['pair']
    assert walk['card_live'] == 'polite'
    assert walk['cell']['url'] == '?meta=test-meta&pair=azumarill,registeel&cell=0v1&setting=rank1'
    assert walk['cell']['cell'] == '0v1'
    # swap: B becomes A and the shield cell is mirrored (A's shields first)
    assert walk['swap']['url'] == '?meta=test-meta&pair=registeel,azumarill&cell=1v0&setting=rank1'
    assert walk['swap']['cell'] == '1v0'


@pytest.mark.node
def test_setting_switch_rewrites_url_tile_and_matrix(walk):
    s = walk['setting']
    assert s['url'] == '?meta=test-meta&setting=rank1' and s['setting'] == 'true'
    t0, t1 = walk['tiles0'], walk['tiles1']
    assert t0[2] != t1[2] and 'PvPoke-default' in t0[2] and 'SP-rank-1' in t1[2]
    assert t0[0] == t1[0] and t0[1] == t1[1]                            # tiles 1, 2 and 4 do not move
    assert all('PvPoke-default' in x for x in walk['labels0']) and all('SP-rank-1-IV' in x for x in walk['labels1'])


@pytest.mark.node
def test_hist_toggle_and_gloss_popover(walk):
    assert walk['hist']['url'].endswith('&setting=rank1&hist=top') and walk['hist']['hist_all'] == 'false'
    g = walk['gloss_open']
    assert g['hidden'] is False and g['text'].endswith('Close') and 'gloss-close' in g['focus']
    assert walk['gloss_closed'] == {'hidden': True, 'focus_back': True}


@pytest.mark.node
def test_typeahead_and_ladder(walk):
    assert walk['clear']['url'] == '?meta=test-meta&setting=rank1&hist=top' and not walk['clear']['pair']
    assert walk['ta_list'] and all('Registeel' in x for x in walk['ta_list'])
    assert walk['ta_enter']['url'] == '?meta=test-meta&pair=registeel,azumarill&setting=rank1&hist=top'
    assert walk['ladder_enter']['url'] == '?meta=test-meta&pair=registeel&setting=rank1&hist=top'


@pytest.mark.node
def test_my_pokemon_copies_storage_and_exact_scores(walk):
    m = walk['mine']
    assert m['url'] == '?meta=test-meta&setting=rank1&hist=top&mode=mine&mon=registeel' and m['mine']
    a = walk['mine_add']
    assert a['url'].endswith('&mon=registeel&ivs=5-10-12,15-15-15') and a['copies'] == 2
    assert json.loads(a['storage']) == {'great|registeel': ['5-10-12', '15-15-15']}
    assert a['focus'] == '<input id="mine-iv-in"' or a['focus'].startswith('<input') and 'mine-iv-in' in a['focus']
    assert a['error'] and '16-0-0' in a['error']                       # the bad token is named, the good ones kept
    ex = walk['exact']
    assert ex['before'] == 0 and len(ex['after']) == 1 and 'Registeel_great.m0.scores.' in ex['after'][0]
    assert not ex['busy']


@pytest.mark.node
def test_picker_and_custom_meta(walk):
    assert walk['picker_open'] == {'hidden': False, 'select': True}
    assert walk['custom']['url'] == '?league=great&mons=registeel,registeel&setting=rank1&hist=top'   # view keys kept
    assert walk['custom']['select'] == ''                               # "(custom)"


@pytest.mark.node
def test_every_state_survives_a_reload(walk):
    r = walk['reload']
    assert r['pair']['url'] == walk['hist']['url'] and r['pair']['pair'] and r['pair']['hist_all'] == 'false'
    assert r['pair']['setting'] == 'true'
    assert r['mine']['url'].endswith('&mon=registeel&ivs=5-10-12,15-15-15') and r['mine']['copies'] == 2


@pytest.mark.node
def test_bare_address_opens_the_first_named_meta(walk):
    """The site index links the page with no query; it used to show an empty
    "Custom meta" picker there."""
    assert walk['bare']['title'] != 'Custom meta' and walk['bare']['matrix'] > 0


@pytest.mark.node
def test_matrix_click_pins_keeps_focus_and_second_click_releases(walk):
    """The pinned cell keeps the focus (before the fix the focus went to the
    first other element with the same data-pair, a rule row in the card, and
    the page scrolled there). The headline tiles are never above the matrix."""
    # hovering previews without touching the URL; the ladder is under the matrix while a card shows
    assert walk['hover'] == {'side0': True, 'url': '?meta=test-meta', 'preview': True, 'card': True, 'ladder': True,
                             'side_ladder': False}
    assert walk['hover_out'] == {'card': False, 'ladder': False, 'side_ladder': True}
    p = walk['pin']
    assert p['url'] == '?meta=test-meta&pair=azumarill,registeel'
    assert p['others'] > 1                      # the selector alone is ambiguous: the control is real
    assert p['in_matrix'] and p['pair'] == '0,1'
    assert p['head_tiles'] == 0
    assert walk['unpin'] == {'url': '?meta=test-meta', 'tiles': 4}


@pytest.mark.node
def test_restore_button_old_hashes_and_bad_keys(walk):
    assert walk['restore_btn'] and '2' in walk['restore_btn']
    assert walk['restored']['url'].endswith('&mon=registeel&ivs=5-10-12,15-15-15') and walk['restored']['copies'] == 2
    assert walk['old_hash'] == '?meta=test-meta&pair=azumarill,registeel'            # hash mapped, then gone
    assert walk['old_focal'] == '?meta=test-meta&mode=mine&mon=registeel'
    e = walk['errors']
    assert e['url'] == '?meta=test-meta' and 'bogus' in e['status']


@pytest.mark.node
def test_chart_column_copy_line_and_rule_rows(walk):
    """A chart column writes its readout; Copy puts the quote on the
    clipboard and says "Copied"; an IV-rule row is a button that opens its
    scenario (keyboard users get Enter and Space from the button itself)."""
    assert walk['bin']['want'] and walk['bin']['got'] == walk['bin']['want']
    r = walk['rule_row']
    assert r and r['tag'] == 'BUTTON' and r['cell'] and f"cell={r['cell']}" in r['url'] and r['sel'] == r['cell']


@pytest.mark.node
def test_compare_zoom_marker_remove_and_old_sections(walk):
    cm = walk['compare']
    assert cm['url'].endswith('&cmp=B') and '&ivs=5-10-12,' in cm['url'] and cm['cmp_card'] == 'B'
    assert len(cm['lists']) == 2 and all('clears' in h for h in cm['lists'])
    assert dict(walk['zoom']) == {'top': 'false', 'all': 'true'}
    mk = walk['marker']
    assert mk['before'] == 'Tap a marker for its numbers.' and mk['after'] != mk['before'] and '>' in mk['after']
    rm = walk['removed']
    assert rm['url'].endswith('&mon=registeel&ivs=5-10-12') and rm['copies'] == 1
    assert json.loads(rm['storage']) == {'great|registeel': ['5-10-12']}
    assert walk['old_section'] == {'url': '?meta=test-meta', 'scrolled': ['how-to-read']}


@pytest.mark.node
def test_phone_width_renders_the_phone_ladder(drive):
    r = drive('phone')
    assert r['state']['pair'] and r['state']['url'] == '?meta=test-meta&pair=azumarill,registeel'
    assert r['ladder_w'] is not None and float(r['ladder_w']) <= 390


# ---------------------------------------------------------------- builder

def test_stage_sprites_hit_home_hit_and_miss(tmp_path):
    from PIL import Image
    cache = tmp_path / 'cache'
    cache.mkdir()
    _png(cache / 'azumarill.png', (256, 256))
    _png(cache / 'cramorant-home.png', (256, 180))
    _png(cache / 'corsola-galarian.png', (100, 100))
    got = BP.stage_sprites(tmp_path / 'out', ['Azumarill', 'Cramorant', 'Corsola (Galarian)', 'Registeel'], cache)
    assert got == {'Azumarill': 'sprites/azumarill.png', 'Cramorant': 'sprites/cramorant.png',
                   'Corsola (Galarian)': 'sprites/corsola-galarian.png'}
    for rel in got.values():
        im = Image.open(tmp_path / 'out' / rel)
        assert im.size == (128, 128) and im.mode == 'P'
    assert sorted(p.name for p in (tmp_path / 'out' / 'sprites').iterdir()) == [
        'azumarill.png', 'corsola-galarian.png', 'cramorant.png']


def test_stage_sprites_without_pillow_copies_and_warns(tmp_path, monkeypatch):
    import sys
    cache = tmp_path / 'cache'
    cache.mkdir()
    _png(cache / 'azumarill.png')
    monkeypatch.setitem(sys.modules, 'PIL', None)
    warned = []
    got = BP.stage_sprites(tmp_path / 'out', ['Azumarill'], cache, warn=warned.append)
    assert got == {'Azumarill': 'sprites/azumarill.png'} and len(warned) == 1 and 'Pillow' in warned[0]
    assert (tmp_path / 'out' / 'sprites' / 'azumarill.png').read_bytes() == (cache / 'azumarill.png').read_bytes()


def test_sprite_species_are_the_plain_cores_and_their_opponents(two_species_export):
    assert BP.sprite_species(two_species_export) == ['Azumarill', 'Registeel']


@pytest.mark.local_artifacts
def test_built_test_page_sprites_exist():
    """The staged test build (userdata/dives/meta_page_test/meta): every
    sprite the config names is on disk."""
    page = REPO_ROOT / 'userdata' / 'dives' / 'meta_page_test' / 'meta' / 'index.html'
    if not page.is_file():
        pytest.skip('no test build')
    cfg = json.loads(re.search(r'id="meta-config">(.*?)</script>', page.read_text(), re.S).group(1))
    assert len(cfg['sprites']) >= 14
    assert all((page.parent / rel).is_file() for rel in cfg['sprites'].values())


# ------------------------------------------------------------ public text

def js_literals(text):
    """String and template literals of a JS source -> [literal text]; a
    template is cut at each ${...}, and the literals inside the hole are
    scanned too. strip_js decides what is a comment or a regex literal (those
    are skipped); the literals themselves are walked here so the template
    holes, which strip_js blanks with the rest, are not lost."""
    stripped, n, out = strip_js(text), len(text), []

    def string(i):
        q, j, buf = text[i], i + 1, []
        while j < n and text[j] != q:
            buf.append(text[j:j + 2] if text[j] == '\\' else text[j])
            j += 2 if text[j] == '\\' else 1
        out.append(''.join(buf))
        return j + 1

    def template(i):
        j, buf = i + 1, []
        while j < n and text[j] != '`':
            if text[j] == '\\':
                buf.append(text[j:j + 2])
                j += 2
            elif text.startswith('${', j):
                out.append(''.join(buf))
                buf = []
                j = hole(j + 2)
            else:
                buf.append(text[j])
                j += 1
        out.append(''.join(buf))
        return j + 1

    def hole(j):
        depth = 1
        while j < n and depth:
            c = text[j]
            if c in '\'"':
                j = string(j)
            elif c == '`':
                j = template(j)
            else:
                depth += (c == '{') - (c == '}')
                j += 1
        return j

    i = 0
    while i < n:
        c = text[i]
        if stripped[i] == c or c.isspace():
            i += 1
        elif c in '\'"':
            i = string(i)
        elif c == '`':
            i = template(i)
        elif text.startswith('//', i):
            i = text.find('\n', i) % (n + 1)
        elif text.startswith('/*', i):
            i = text.find('*/', i) + 2
        else:                       # a regex literal: what strip_js blanked, up to the line end
            while i < n and stripped[i] == ' ' and text[i] != '\n':
                i += 1
    return out


VISIBLE_ATTR = re.compile(r'\b(?:aria-label|title|placeholder|alt)="([^"]*)')
PATH_DATA = re.compile(r'[MLHVCSQTAZmlhvcsqtaz0-9.,\s-]+')


def text_runs(piece):
    """The text a literal piece can show, markup removed: the runs between
    tags (a tag's tail at the start, `...">`, and an unfinished tag at the
    end count as markup) plus the values of visible attributes (aria-label,
    title, placeholder, alt). Whitespace collapsed; empty runs dropped."""
    runs = VISIBLE_ATTR.findall(piece)
    s = re.sub(r'^[^<>]*"\s*/?>', '\n', piece)        # the tail of a tag opened in an earlier piece
    s = re.sub(r'<[^<>]*>', '\n', s)                   # whole tags
    s = re.sub(r'<[^<>]*$', '\n', s)                   # a tag left open for the next piece
    runs += s.split('\n')
    return [r for r in (' '.join(x.split()) for x in runs) if r]


def page_sentences():
    """Every text run of 4 or more words in the literals of the page's JS
    files, inside markup or not (SPEC 6.2: every literal >= 4 words)."""
    got = set()
    for name in PAGE_JS:
        for piece in js_literals((SCRIPTS / name).read_text()):
            if piece.startswith('./'):
                continue
            for r in text_runs(piece):
                if len(re.findall(r"[A-Za-z][A-Za-z'-]*", r)) >= 4 and not PATH_DATA.fullmatch(r) and '="' not in r:
                    got.add(r)
    return got


def test_text_runs_see_prose_inside_markup():
    """Positive controls: a sentence wrapped in markup, split across pieces or
    in an aria-label is still a run to pin (the old scanner skipped every
    piece with a tag in it)."""
    assert text_runs('<p class="x">Always build your Pokemon for this.</p>') == ['Always build your Pokemon for this.']
    assert text_runs('">Players should never switch here.</b> <i>') == ['Players should never switch here.']
    assert text_runs('takes 2 instead of 3 at Defense >= ') == ['takes 2 instead of 3 at Defense >=']
    assert text_runs('<button aria-label="Swap A and B">swap</button>') == ['Swap A and B', 'swap']
    assert PATH_DATA.fullmatch('M2 2h12L2 14z')


def test_js_literal_scanner_self_test():
    src = ("const a = 'one two three four'; // 'not a literal here'\n"
           "const b = `x ${y ? 'inner hole words here' : `t`} five six seven eight`; const r = /a 'b' c/;\n")
    lits = js_literals(src)
    assert 'one two three four' in lits and ' five six seven eight' in lits and 'inner hole words here' in lits
    assert not any('not a literal' in s for s in lits) and 'b' not in lits


def test_public_text_is_pinned():
    """Every sentence the page can show is fixed wording reviewed in
    tests/data/meta_report_strings.txt (data fills only the ${...} holes).
    A new or changed sentence fails here until the pin file is updated."""
    pinned = {line for line in STRINGS.read_text().splitlines() if line and not line.startswith('#')}
    got = page_sentences()
    assert len(got) >= 50 and len(pinned) >= 50
    assert sorted(got - pinned) == [], 'new page text: add it to tests/data/meta_report_strings.txt'
    assert sorted(pinned - got) == [], 'pinned text no longer in the page: remove it from the pin file'


BRITISH = re.compile(r'\b(colour|behaviour|analys(?:e|ed|es|ing)|favourite|optimis(?:e|ed|ing)|centre|defence|'
                     r'honour|labelled|labelling|travelled|modelling|cancelled|organis(?:e|ed)|recognis(?:e|ed)|'
                     r'licence|grey|catalogue|programme|summaris(?:e|ed)|initialis(?:e|ed)|minimis(?:e|ed)|'
                     r'maximis(?:e|ed)|normalis(?:e|ed)|visualis(?:e|ed|ation))\b', re.I)


def test_no_british_spellings_in_the_page_sources():
    assert BRITISH.findall('the Colour and the defence were analysed') == ['Colour', 'defence', 'analysed']
    hits = {}
    for name in PAGE_JS + PAGE_CSS:
        text = (SCRIPTS / name).read_text()
        found = BRITISH.findall(text)
        if found:
            hits[name] = found
    hits.update({'strings': BRITISH.findall(STRINGS.read_text())} if BRITISH.findall(STRINGS.read_text()) else {})
    assert hits == {}


def test_no_stubs_debugging_or_replaced_ui_in_the_page_sources():
    """No notImplemented stubs, XXX debug markers, console.log, or code of the
    replaced UI (renderReport, the CAP panel, the eager SCORES loop)."""
    bad = re.compile(r'\bnotImplemented\b|\bXXX\b|\bconsole\.log\b|\brenderReport\b|\brenderCmpPanel\b|'
                     r'\bonScores\b|\brenderFocal\b|\brenderGlance\b|\bcmp-panel\b|\bTODO\b')
    assert bad.search('x = notImplemented("a")') and bad.search('hooks.onScores(m)')       # positive controls
    hits = {}
    for name in PAGE_JS + PAGE_CSS:
        found = bad.findall((SCRIPTS / name).read_text())
        if found:
            hits[name] = found
    assert hits == {}
    app = (SCRIPTS / 'meta_report_app.js').read_text()
    assert 'renderDetail' in app and 'loadFocalScores' in app              # what replaced them


def test_built_page_has_no_british_spellings_or_stub_markers(built_page):
    text = built_page.read_text()
    assert 'MRV.renderDetail = renderDetail' in text                        # positive control: the views are inlined
    assert BRITISH.findall(text) == []
    assert not re.search(r'\bnotImplemented\b|\bXXX:', text)
