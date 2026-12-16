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

import render_pogodives_strategy_article as art  # noqa: E402
from cramorant_certify import BAR, RECORD_VERSION  # noqa: E402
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


def test_every_owner_slot_ships_empty():
    """The slots are the owner's text; Claude does not fill them."""
    assert art.OWNER_SLOTS and all(v is None for v in art.OWNER_SLOTS.values())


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


def _page(path, league, seats, strat):
    idx = np.arange(4096)
    data = {'species': 'Cramorant', 'league': league, 'cpCap': 1500,
            'movesets': [{'label': 'PECK / DIVE, FLY', 'fast': 'PECK',
                          'charged': ['DIVE', 'FLY']}],
            'opponents': OPPS, 'oppLinks': [None, None],
            'ivA': (idx // 256).tolist(), 'ivD': (idx // 16 % 16).tolist(),
            'ivS': (idx % 16).tolist(), 'spRanks': (idx + 1).tolist(),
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


def _site(tmp_path, monkeypatch, seats, record, rank7_best=False,
          moves_2x=False):
    """GL + UL pages. Strat = PvPoke (600) except 1-1, where rank 1 (IV 0)
    wins at 610; ``rank7_best``: IV 6 wins there at 620; ``moves_2x``: the
    2-0 row moves (the opponent's U1 on a both-seat page)."""
    strat = np.full((4096, 9, len(OPPS)), 600, dtype='<u2')
    strat[0, S['1-1'], :] = 610
    if rank7_best:
        strat[6, S['1-1'], :] = 620
    if moves_2x:
        strat[100, S['2-0'], 1] = 450
    web = tmp_path / 'web'
    for lg in ('great', 'ultra'):
        _page(web / f'cramorant-{lg}-league' / 'index.html', lg, seats, strat)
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
              'Ultra\nLeague passes it everywhere'):
        assert s in html, s
    assert lead_args == [None]          # the lab's pvpoke_dp opponents


def test_both_seat_pages_block_the_false_claims(tmp_path, monkeypatch):
    _site(tmp_path, monkeypatch, 'both', _rec(2), rank7_best=True,
          moves_2x=True)
    blocked = art.build(tmp_path / 'o', check_claims=True)
    assert set(blocked) >= {'hero', 'methods_bar', 'ul_bar', 'flat_panels',
                            'ul_deference_flag', 'iv_short_answer',
                            'iv_build_advice'}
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
              'ul_deference_flag', 'iv_short_answer', 'iv_build_advice'):
        assert f'SLOT[{k}]' in html, k
    assert 'SLOT[methods_bar] 1,440' in html
    for s in ('never worse than', 'at-or-above PvPoke',
              'is the outright best build', 'zero by design',
              'passes it everywhere'):
        assert s not in html, s
    # The computed verdict: rank 1 (0/0/0) against the best, rank 7 (0/0/6).
    assert 'below the best-scoring spread, <b>0/0/6</b> (stat-product rank 7' in html
    assert lead_args == [pogodives_dp]  # the corpus on both seats


def test_mismatched_record_is_refused(tmp_path, monkeypatch):
    _site(tmp_path, monkeypatch, 'both', _rec(1))
    with pytest.raises(SystemExit, match='predates the bar'):
        art.build(tmp_path / 'o', check_claims=True)
    _site(tmp_path, monkeypatch, None, _rec(2))
    with pytest.raises(SystemExit, match='focal-only'):
        art.build(tmp_path / 'o', check_claims=True)
