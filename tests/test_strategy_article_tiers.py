"""The Cramorant strategy article on both seats (PLAN2 C4, CRITIQUE2 F6).

Pre-fix (HEAD 384743b), MEASURED on the synthetic pages below or read
from the code:

- ``_sim(cram, opp, shields, pogodives=True)`` put ``pvpoke_dp`` on the
  opponent's seat whatever the page held, so on a both-seat page its
  re-sim was SP, not the page's SS (``test_showcase_resim_follows_the_page``).
- ``_lead_guard_effect()`` ran the lab corpus against ``pvpoke_dp``
  opponents only.
- ``build()`` exited with "rank 1 is no longer the best-scoring spread"
  when any spread out-scored stat-product rank 1 (on the SS grid of the GL
  Peck / Dive + Fly page the best is rank 7, 560.114 vs 560.008, MEASURED
  ``userdata/lab/hold_bug/p8_design/rank1_probe.py``); it now computes the
  verdict.
- ``build()`` printed any record's cell count under "the plan had to be
  at-or-above PvPoke's" (a version-2 record certifies SS vs US); it now
  refuses a record that does not describe the pages and slots the
  sentence.

On today's focal-only pages with the version-1 record the render is
byte-identical to the pre-C4 script (MEASURED by hand at C4 on the live
site pages; ``test_focal_only_render_keeps_every_v1_sentence`` pins the
sentences). Pages here are written under tmp_path; nothing touches
userdata/website, userdata/certify or a cache.
"""
import base64
import gzip
import json
import sys
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'scripts'))
sys.path.insert(0, str(REPO / 'src'))

import cramorant_certify as CC  # noqa: E402
import render_pogodives_strategy_article as art  # noqa: E402
from cramorant_certify import BAR, RECORD_VERSION  # noqa: E402
from deep_dive_lib.sweep import compute_iv_metadata  # noqa: E402
from gopvpsim.battle import pogodives_dp, pvpoke_dp  # noqa: E402

S = {lab: i for i, lab in enumerate(art.SCEN_LABELS)}


# --- fast: the pieces -------------------------------------------------------

def test_strat_config_reads_the_seat_marker():
    assert art._strat_config({'stratSeats': 'both'}) == 'SS'
    assert art._strat_config({}) == 'SP'
    assert art._strat_config({'stratSeats': 'focal'}) == 'SP'


@pytest.mark.parametrize('config, want', [
    ('PP', (pvpoke_dp, pvpoke_dp)),
    ('SS', (pogodives_dp, pogodives_dp)),
    ('SP', (pogodives_dp, pvpoke_dp)),
])
def test_showcase_resim_follows_the_page(monkeypatch, config, want):
    """Pre-fix the strat re-sim was always (pogodives_dp, pvpoke_dp)."""
    seen = {}

    class Mon:
        def reset_for_battle(self, *a):
            pass

    def fake_sim(a, b, charged_policy_0, charged_policy_1, log):
        seen['pols'] = (charged_policy_0, charged_policy_1)

    monkeypatch.setattr(art, 'simulate', fake_sim)
    art._sim(Mon(), Mon(), (1, 1), config)
    assert seen['pols'][0] is want[0] and seen['pols'][1] is want[1]


def _rec(version, n=7, stride=1, **kw):
    base = {'cells': [{}] * n, 'bar_failures': 0, 'exemption_violations': 0}
    if version == 2:
        base.update(record_version=RECORD_VERSION, bar=BAR, stride=stride)
    return {**base, **kw}


def test_cert_summary_pairs_record_and_pages():
    assert art._cert_summary(_rec(1), 'SP') == {
        'version': 1, 'n_cells': 7, 'bar_failures': 0, 'bar': None}
    assert art._cert_summary(_rec(2), 'SS')['version'] == RECORD_VERSION
    refused = [
        (_rec(1), 'SS'),                       # pre-bar record, both-seat pages
        (_rec(2), 'SP'),                       # SS-vs-US record, focal pages
        (_rec(2, stride=13), 'SS'),            # not full resolution
        (_rec(2, record_version=3), 'SS'),     # unknown version
        (_rec(2, bar='something else'), 'SS'),
        (_rec(1, bar_failures=1), 'SP'),
    ]
    for rec, config in refused:
        with pytest.raises(SystemExit):
            art._cert_summary(rec, config)


def test_iv_verdict_is_computed_not_asserted():
    ranks = [1, 2, 3, 4, 5, 6, 7]
    # The MEASURED SS case: rank 7 out-scores rank 1 by 0.106.
    v = art._iv_verdict([560.008, 1, 1, 1, 1, 1, 560.114], ranks)
    assert v == {'rank1': 0, 'best': 6, 'rank1_is_best': False}
    v = art._iv_verdict([560.008, 1, 1, 1, 1, 1, 559.0], ranks)
    assert v['rank1_is_best'] and v['best'] == 0
    v = art._iv_verdict([5, 5, 1], [2, 1, 3])     # tie: rank 1 wins it
    assert v == {'rank1': 1, 'best': 1, 'rank1_is_best': True}


def test_owner_slots_block_until_filled(monkeypatch):
    monkeypatch.setattr(art, 'OWNER_SLOTS', {'hero': None, 'ul_bar': None})
    cond = {'hero': True, 'ul_bar': False}
    assert art._blocked_claims(cond) == ['hero']
    assert art._claim('ul_bar', cond, {}, 'original') == 'original'
    monkeypatch.setattr(art, 'OWNER_SLOTS', {'hero': 'x {n:,}', 'ul_bar': None})
    assert art._blocked_claims(cond) == []
    assert art._claim('hero', cond, {'n': 1234}, 'original') == 'x 1,234'


def _empty_slots(monkeypatch):
    monkeypatch.setattr(art, 'OWNER_SLOTS', dict.fromkeys(art.OWNER_SLOTS))


def test_shipped_owner_text_renders_on_both_seat_pages(tmp_path, monkeypatch):
    """The slots carry the owner-approved text (2026-12-16; before that
    every slot shipped None and a both-seat render refused with 'blocked
    claims'). Each must format with the fields its site passes."""
    assert all(art.OWNER_SLOTS.values())
    _site(tmp_path, monkeypatch, 'both', _rec(2, n=1440), rank7_best=True,
          moves_2x=True)
    assert art.build(tmp_path / 'o', check_claims=True) == []
    art.build(tmp_path / 'o')
    html = (tmp_path / 'o' / 'index.html').read_text()
    for s in ('over a Cramorant that does not follow it',
              'asks a sharper question', '(1,440 cells',
              'the quiet ones', 'still a sound default',
              'it defers to PvPoke\'s\nplan entirely'.replace('\n', ' '),
              'not a comparison with never-bait'):
        assert s in html, s


def test_rows_identical():
    n = 2
    a = [600] * (4096 * 9 * n)
    b = list(a)
    assert art._rows_identical(a, b, n, ('2-0', '2-1'))
    b[5 * 9 * n + S['2-1'] * n + 1] = 601
    assert not art._rows_identical(a, b, n, ('2-0', '2-1'))
    assert art._rows_identical(a, b, n, ('2-0',))


# --- build() on synthetic pages ---------------------------------------

OPPS = ['Cramorant', 'Azumarill']
# Real GL stat-product ranks (rank 1 sits below the mirror's attack, as on
# the live page; IV 0 = 0/0/0 does not: attack 124.46 vs about 121.25).
_META = compute_iv_metadata('Cramorant', 'great')
_BY_SP = sorted(range(4096), key=lambda i: -_META[i]['stat_product'])
SP_RANKS = [0] * 4096
for _r, _i in enumerate(_BY_SP, 1):
    SP_RANKS[_i] = _r
R1, R7 = _BY_SP[0], _BY_SP[6]


def _sp(i):
    m = _META[i]
    return f"{m['atk_iv']}/{m['def_iv']}/{m['sta_iv']}"


def _spec(name, league):
    from deep_dive_lib.opponents import resolve_opp_ivs
    from gopvpsim.data import get_default_moveset
    fast, charged = get_default_moveset(name, league=league)
    return {'species': name, 'shadow': False, 'fast': fast,
            'charged': list(charged),
            'byOppIv': {m: {'ivs': list(resolve_opp_ivs(name, league, False, m))}
                        for m in CC.OPP_IV_MODES}}


def _page(path, league, seats, strat):
    idx = np.arange(4096)
    data = {'species': 'Cramorant', 'league': league, 'cpCap': 1500,
            'movesets': [{'label': 'PECK / DIVE, FLY', 'fast': 'PECK',
                          'charged': ['DIVE', 'FLY']}],
            'opponents': OPPS, 'oppLinks': [None, None],
            'oppSpecs': [_spec(o, league) for o in OPPS],
            'ivA': (idx // 256).tolist(), 'ivD': (idx // 16 % 16).tolist(),
            'ivS': (idx % 16).tolist(), 'spRanks': SP_RANKS,
            **({'stratSeats': seats} if seats else {})}
    pp = np.full((4096, 9, len(OPPS)), 600, dtype='<u2')
    grids = {'0_pvpoke': pp, '0_pvpoke:nobait': pp,
             '0_pvpoke:pogodives': strat}
    gz = {k: base64.b64encode(gzip.compress(
        np.ascontiguousarray(v, dtype='<u2').tobytes())).decode()
        for k, v in grids.items()}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('<html><script>var DATA = ' + json.dumps(data)
                    + ';\nvar SCORES_GZ = ' + json.dumps(gz) + ';\n</script>')
    return data


def _us_artifact(adir, page, league, data, us, stride=1, **stamps):
    """A finished US artifact for ``page``: ``us`` (4096, 9, n_opp) in
    the hero's slice, 0 everywhere else (a wrong slice shows)."""
    _d, tensors = CC.load_page(page)
    arr = np.zeros((len(CC.SLICES), 4096, 9, len(OPPS)), dtype='<u2')
    arr[CC.SLICES.index(('pvpoke', 'bait', '', '50', ''))] = us
    meta = {**CC.artifact_stamps(data, league, tensors, stride),
            'configs': ['US'], **stamps}
    CC.write_artifact(CC.artifact_path(adir, league, data), meta,
                      {'US': arr[:, ::stride]},
                      np.ones((len(CC.UNITS), len(OPPS)), dtype=bool))


def _site(tmp_path, monkeypatch, seats, record, rank7_best=False,
          moves_2x=False, high_atk_best=False, us=None):
    """GL + UL pages. Strat = PvPoke (600) except 1-1, where stat-product
    rank 1 (R1) wins at 610; ``rank7_best``: rank 7 (R7) wins there at 620; ``high_atk_best``:
    15/0/0 (IV 3840, above the mirror's attack) wins there at 640;
    ``moves_2x``: the 2-0 row moves (the opponent's U1 on a both-seat
    page). Both-seat pages get stride-1 US artifacts under tmp_path:
    ``us[league]`` (4096, 9, n_opp), default US = the strat grid."""
    strat = np.full((4096, 9, len(OPPS)), 600, dtype='<u2')
    strat[R1, S['1-1'], :] = 610
    if rank7_best:
        strat[R7, S['1-1'], :] = 620
    if high_atk_best:
        strat[15 * 256, S['1-1'], :] = 640
    if moves_2x:
        strat[100, S['2-0'], 1] = 450
    web = tmp_path / 'web'
    adir = tmp_path / 'u1only'
    for lg in ('great', 'ultra'):
        page = web / f'cramorant-{lg}-league' / 'index.html'
        data = _page(page, lg, seats, strat)
        if seats == 'both':
            _us_artifact(adir, page, lg, data,
                         strat if us is None else us[lg])
    monkeypatch.setattr(art, 'US_ARTIFACT_DIR', adir)
    rec = tmp_path / 'record.json'
    rec.write_text(json.dumps(record))
    monkeypatch.setattr(art, 'WEBSITE', web)
    monkeypatch.setattr(art, 'CERT_RECORD', rec)
    lead_args = []

    def lead(opp_policy=None):
        lead_args.append(opp_policy)
        return {'cells': 10, 'moved': 0, 'flips': 0}

    monkeypatch.setattr(art, '_showcases_html', lambda pages: '')
    monkeypatch.setattr(art, '_lead_guard_effect', lead)
    monkeypatch.setattr(art, '_lift_chrome', lambda: ('<style></style>', ''))
    monkeypatch.setattr(art, '_lift_plotly', lambda: '')
    return lead_args


def test_focal_only_render_keeps_every_v1_sentence(tmp_path, monkeypatch):
    lead_args = _site(tmp_path, monkeypatch, None, _rec(1, n=720))
    assert art.build(tmp_path / 'o', check_claims=True) == []
    art.build(tmp_path / 'o')
    html = (tmp_path / 'o' / 'index.html').read_text()
    for s in ("certified never worse than\nPvPoke's plan",
              "at-or-above PvPoke's in every single shield scenario",
              '720 cells in the current\ncertification, 0 of them below',
              'is the outright best build',
              'The short answer: max stat product.',
              'The flat 2-0 and 2-1 panels are the\ndeference rule',
              'rows are zero by design',
              'Ultra\nLeague passes it everywhere',
              'rank-1 sits\njust below it',
              'simply defers to PvPoke entirely.'):
        assert s in html, s
    assert lead_args == [None]          # the lab's pvpoke_dp opponents


def test_both_seat_pages_block_the_false_claims(tmp_path, monkeypatch):
    _empty_slots(monkeypatch)
    _site(tmp_path, monkeypatch, 'both', _rec(2), rank7_best=True,
          moves_2x=True)
    blocked = art.build(tmp_path / 'o', check_claims=True)
    assert set(blocked) >= {'hero', 'methods_bar', 'ul_bar', 'flat_panels',
                            'ul_deference_flag', 'iv_short_answer',
                            'iv_build_advice', 'nb_note_tail',
                            'pvpoke_defers'}
    assert 'iv_mirror_cost' not in blocked   # rank 1 is below the mirror
    with pytest.raises(SystemExit, match='blocked claims'):
        art.build(tmp_path / 'o')       # pre-fix: "rank 1 is no longer ..."


def test_both_seat_render_with_owner_text(tmp_path, monkeypatch):
    lead_args = _site(tmp_path, monkeypatch, 'both', _rec(2, n=1440),
                      rank7_best=True, moves_2x=True)
    monkeypatch.setattr(art, 'OWNER_SLOTS', {
        k: f'SLOT[{k}]' + (' {n_cells:,}' if k == 'methods_bar' else '')
        for k in art.OWNER_SLOTS})
    art.build(tmp_path / 'o')
    html = (tmp_path / 'o' / 'index.html').read_text()
    for k in ('hero', 'methods_bar', 'ul_bar', 'flat_panels',
              'ul_deference_flag', 'iv_short_answer', 'iv_build_advice',
              'nb_note_tail', 'pvpoke_defers'):
        assert f'SLOT[{k}]' in html, k
    assert 'SLOT[methods_bar] 1,440' in html
    # Pre-fix (2f2f946) the never-bait note tail and the "defers to PvPoke
    # entirely" paragraph rendered unchanged on these both-seat pages.
    for s in ('never worse than', 'at-or-above PvPoke',
              'is the outright best build', 'zero by design',
              'passes it everywhere', 'no-negative-cells guarantee',
              'simply defers to PvPoke entirely',
              'the plan\n<em>is</em> PvPoke'):
        assert s not in html, s
    # The computed verdict: rank 1 against the best, rank 7.
    assert (f'below the best-scoring spread, <b>{_sp(R7)}</b> '
            '(stat-product rank 7') in html
    assert lead_args == [pogodives_dp]  # the corpus on both seats


def test_mismatched_record_is_refused(tmp_path, monkeypatch):
    _site(tmp_path, monkeypatch, 'both', _rec(1))
    with pytest.raises(SystemExit, match='predates the bar'):
        art.build(tmp_path / 'o', check_claims=True)
    _site(tmp_path, monkeypatch, None, _rec(2))
    with pytest.raises(SystemExit, match='focal-only'):
        art.build(tmp_path / 'o', check_claims=True)


def test_pvpoke_defers_blocks_on_focal_pages_with_moved_rows(tmp_path,
                                                             monkeypatch):
    """Focal-only pages whose 2-0 row moved: the "defers to PvPoke
    entirely" sentence is false even without the both-seat strat."""
    _empty_slots(monkeypatch)
    _site(tmp_path, monkeypatch, None, _rec(1), moves_2x=True)
    blocked = art.build(tmp_path / 'o', check_claims=True)
    assert {'pvpoke_defers', 'flat_panels', 'ul_deference_flag'} <= set(blocked)
    assert 'hero' not in blocked


def test_mirror_cost_sentence_blocks_when_best_is_the_mirror_build(
        tmp_path, monkeypatch):
    """The best spread clears the mirror's attack, so it IS the mirror
    build and out-scores rank 1. Pre-fix (2f2f946, MEASURED on this site
    with every slot filled) the page printed "clears it for about -3.3
    points of overall average (-0.6%)" under "rank-1 sits just below it"
    (15/0/0 is the best and the mirror build); before C4 the rank-1 SystemExit
    kept that sentence true."""
    _empty_slots(monkeypatch)
    _site(tmp_path, monkeypatch, None, _rec(1), high_atk_best=True)
    blocked = art.build(tmp_path / 'o', check_claims=True)
    assert 'iv_mirror_cost' in blocked
    monkeypatch.setattr(art, 'OWNER_SLOTS', {
        k: f'SLOT[{k}]' + (' {r1_minus_mb:.1f}' if k == 'iv_mirror_cost'
                           else '')
        for k in art.OWNER_SLOTS})
    art.build(tmp_path / 'o')
    html = (tmp_path / 'o' / 'index.html').read_text()
    assert 'SLOT[iv_mirror_cost] -' in html
    assert 'clears it for about' not in html
    assert 'rank-1 sits\njust below it' not in html


def test_mirror_cost_slot_gets_the_natural_sign(tmp_path, monkeypatch):
    """mb_minus_r1 = mirror build minus rank 1, positive when the mirror
    build out-scores rank 1. Pre-fix (9183c71) only r1_minus_mb existed
    and a slot naming {mb_minus_r1} raised KeyError (MEASURED)."""
    _site(tmp_path, monkeypatch, None, _rec(1), high_atk_best=True)
    monkeypatch.setattr(art, 'OWNER_SLOTS', {
        k: f'SLOT[{k}]' + (' {r1_minus_mb:.6f}|{mb_minus_r1:.6f}|'
                           if k == 'iv_mirror_cost' else '')
        for k in art.OWNER_SLOTS})
    art.build(tmp_path / 'o')
    html = (tmp_path / 'o' / 'index.html').read_text()
    a, b = html.split('SLOT[iv_mirror_cost] ')[1].split('|')[:2]
    assert float(b) > 0 and float(a) == -float(b)


# --- the plan's own value for the owner slots -------------------------

PLAN_SLOTS = ('hero', 'methods_bar', 'ul_bar')


def _plan_us():
    """US grids for _site(moves_2x=True): GL gains 300 (0-0 vs Azumarill)
    + 1 (R1 at 1-1) and loses 1 (IV 100 at 2-0, where SS is 450), plus a
    rating-only change; UL gains 77 (2-2 vs Cramorant)."""
    gl = np.full((4096, 9, len(OPPS)), 600, dtype='<u2')
    gl[R1, S['1-1'], :] = 610
    gl[:300, S['0-0'], 1] = 450
    gl[R1, S['1-1'], 0] = 400
    gl[200:400, S['1-2'], 0] = 700
    ul = np.full((4096, 9, len(OPPS)), 600, dtype='<u2')
    ul[R1, S['1-1'], :] = 610
    ul[100, S['2-0'], 1] = 450
    ul[:77, S['2-2'], 0] = 499
    return {'great': gl, 'ultra': ul}


def _recount(tmp_path, league):
    """(net, pts) of SS over US on the hero's cells, straight from the
    page tensor and the artifact."""
    page = tmp_path / 'web' / f'cramorant-{league}-league' / 'index.html'
    data, tensors = CC.load_page(page)
    ss = tensors['0_pvpoke:pogodives'].reshape(4096, 9, -1).astype(int)
    _m, arrays, _done = CC.read_artifact(
        CC.artifact_path(tmp_path / 'u1only', league, data))
    us = arrays['US'][CC.SLICES.index(('pvpoke', 'bait', '', '50', ''))]
    us = us.astype(int)
    net = int(((us < 500) & (ss >= 500)).sum() - ((us >= 500) & (ss < 500)).sum())
    return net, net / ss.size * 100


def _fill_plan_slots(monkeypatch):
    monkeypatch.setattr(art, 'OWNER_SLOTS', {
        k: f'SLOT[{k}]' + (' {plan_gl_net}|{plan_ul_net}|{plan_gl_pts:.9f}|'
                           '{plan_ul_pts:.9f}|' if k in PLAN_SLOTS else '')
        for k in art.OWNER_SLOTS})


def test_plan_value_fields_equal_a_recount(tmp_path, monkeypatch):
    """plan_{gl,ul}_{net,pts}: SS over US on the hero's cells. Pre-fix
    (9183c71) a slot naming {plan_gl_net} raised KeyError: 'plan_gl_net'
    (MEASURED on this site)."""
    _site(tmp_path, monkeypatch, 'both', _rec(2), rank7_best=True,
          moves_2x=True, us=_plan_us())
    _fill_plan_slots(monkeypatch)
    art.build(tmp_path / 'o')
    html = (tmp_path / 'o' / 'index.html').read_text()
    gl_net, gl_pts = _recount(tmp_path, 'great')
    ul_net, ul_pts = _recount(tmp_path, 'ultra')
    assert (gl_net, ul_net) == (300, 77)      # non-trivial, and distinct
    want = f'{gl_net}|{ul_net}|{gl_pts:.9f}|{ul_pts:.9f}|'
    for k in PLAN_SLOTS:
        assert f'SLOT[{k}] {want}' in html, k


def test_plan_value_is_not_the_pvpoke_comparison(tmp_path, monkeypatch):
    """US = the strat grid: the plan adds 0 over U1 even though SS vs PP
    (the hero's pv_gl_net) is non-zero on the same pages."""
    _site(tmp_path, monkeypatch, 'both', _rec(2), rank7_best=True,
          moves_2x=True)
    _fill_plan_slots(monkeypatch)
    monkeypatch.setitem(art.OWNER_SLOTS, 'hero',
                        'SLOT[hero] {plan_gl_net}|{pv_gl_net}|')
    art.build(tmp_path / 'o')
    html = (tmp_path / 'o' / 'index.html').read_text()
    assert 'SLOT[hero] 0|-1|' in html


def _break(tmp_path, how):
    """Spoil the GL article page's US artifact; return the certifier's own
    message for it (None for the stride case, which load_artifact
    accepts)."""
    page = tmp_path / 'web' / 'cramorant-great-league' / 'index.html'
    data, tensors = CC.load_page(page)
    adir = tmp_path / 'u1only'
    apath = CC.artifact_path(adir, 'great', data)
    meta, arrays, done = CC.read_artifact(apath)
    if how == 'missing':
        apath.unlink()
    elif how == 'engine':
        CC.write_artifact(apath, {**meta, 'engine': 'deadbeef0000'}, arrays,
                          done)
    elif how == 'unfinished':
        CC.write_artifact(apath, meta, arrays, np.zeros_like(done))
    elif how == 'stride':
        _us_artifact(adir, page, 'great', data,
                     arrays['US'][CC.SLICES.index(('pvpoke', 'bait', '',
                                                   '50', ''))], stride=1024)
        return None
    with pytest.raises(CC.ArtifactError) as e:
        CC.load_artifact(data, 'great', tensors, adir)
    return str(e.value)


@pytest.mark.parametrize('how, match', [
    ('missing', 'no US artifact.*--simulate-us'),
    ('engine', 'refused: engine.*--simulate-us'),
    ('unfinished', 'unfinished'),
    ('stride', 'artifact stride 1024; a publishable record needs stride 1'
               '.*--simulate-us --stride 1'),
])
def test_plan_value_refuses_a_bad_us_artifact(tmp_path, monkeypatch, how,
                                              match):
    """No number from a missing / mis-stamped / unfinished / coarse US
    artifact: the render stops with the certifier's message and writes
    nothing."""
    _site(tmp_path, monkeypatch, 'both', _rec(2), rank7_best=True,
          moves_2x=True, us=_plan_us())
    _fill_plan_slots(monkeypatch)
    msg = _break(tmp_path, how)
    with pytest.raises(SystemExit, match=match) as e:
        art.build(tmp_path / 'o')
    if msg is not None:
        assert str(e.value) == msg
    assert not (tmp_path / 'o' / 'index.html').exists()


def test_focal_only_pages_need_no_us_artifact(tmp_path, monkeypatch):
    """Today's pages: no artifact read, no plan fields (a slot naming one
    fails loudly rather than printing a number)."""
    _site(tmp_path, monkeypatch, None, _rec(1), high_atk_best=True)
    monkeypatch.setattr(art, 'US_ARTIFACT_DIR', tmp_path / 'nowhere')
    monkeypatch.setattr(art, 'OWNER_SLOTS', {
        k: f'SLOT[{k}]' for k in art.OWNER_SLOTS})
    art.build(tmp_path / 'o')
    monkeypatch.setitem(art.OWNER_SLOTS, 'iv_mirror_cost', '{plan_gl_net}')
    with pytest.raises(KeyError, match='plan_gl_net'):
        art.build(tmp_path / 'o2')
