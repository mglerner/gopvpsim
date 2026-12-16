"""pvpoke_sandbox: replayable pvpoke.com link generation + verification.

Adopted 2026-08-27 after two adversarial reviews (skeptic_sandbox_lib /
skeptic_sandbox_links, scratchpad); these tests pin the six gating
fixes those reviews mandated, each of which FAILS against the pre-fix
library. Needs node + the ../pvpoke checkout, hence local_artifacts.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

pytestmark = pytest.mark.local_artifacts

_PVPOKE = Path(__file__).resolve().parents[2] / 'pvpoke'
if not _PVPOKE.exists():
    pytest.skip('../pvpoke checkout not present', allow_module_level=True)

from pvpoke_sandbox import (  # noqa: E402
    PokeSpec,
    move_pools,
    sandbox_url,
    timeline_to_actions,
    verify_url,
)


def test_no_phantom_return_in_pools():
    """Gating fix 1: the level25CP gate must match JS semantics --
    kingler at 1500 has NO RETURN entry (pre-fix: phantom RETURN
    shifted every later index; VICE_GRIP decoded as WATER_PULSE)."""
    fast, charged = move_pools('kingler', 1500)
    assert 'RETURN' not in charged
    assert 'VICE_GRIP' in charged


def test_single_charged_move_pads_move_segment():
    """Gating fix 3: one-charged-move specs emit a trailing -0 so
    PvPoke does not auto-select a second charged move."""
    spec = PokeSpec('cramorant', level=26.0, ivs=(5, 15, 13),
                    fast='PECK', charged=['DIVE'])
    url = sandbox_url(1500, spec, PokeSpec('azumarill', level=43.0,
                                           ivs=(4, 15, 13), fast='BUBBLE',
                                           charged=['ICE_BEAM']),
                      (0, 0), [])
    segs = url.rstrip('/').split('/')
    assert segs[-3].endswith('-0') and segs[-2].endswith('-0')


def test_mirror_timeline_refused():
    """Gating fix 2: mirror matches cannot be actor-attributed from
    names; timeline_to_actions must refuse rather than silently
    misattribute (pre-fix: every action went to player 0). Since X1 the
    refusal (code 'm') applies only to a result WITHOUT charged_events;
    with them the mirror is transcribed (see
    test_mirror_links_replay_through_pvpoke below)."""
    import types
    from gopvpsim.battle import simulate, pvpoke_dp
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
    from cramorant_policy_lab import make_bp
    from pvpoke_sandbox import SandboxLinkRefused
    a = make_bp('Cramorant', 'great', False, 'PECK', ['DIVE', 'FLY'])
    b = make_bp('Cramorant', 'great', False, 'PECK', ['DIVE', 'FLY'])
    a.reset_for_battle(1, b)
    b.reset_for_battle(1, a)
    r = simulate(a, b, charged_policy_0=pvpoke_dp,
                 charged_policy_1=pvpoke_dp, log=True)
    display_only = types.SimpleNamespace(timeline=r.timeline)
    with pytest.raises(SandboxLinkRefused) as exc:
        timeline_to_actions(display_only, a, b)
    assert exc.value.code == 'm'
    acts, _auto = timeline_to_actions(r, a, b)
    assert {x.actor for x in acts} == {0, 1}, acts


def test_level_cap_sandbox_url_refused():
    """Gating fix 6: sandbox routing rejects CP-dash-cap segments
    upstream (.htaccess uses (\\d+) for sandbox rules); the lib must
    refuse loudly instead of emitting a 404 link."""
    spec = PokeSpec('cramorant', level=26.0, ivs=(5, 15, 13),
                    fast='PECK', charged=['DIVE', 'FLY'])
    other = PokeSpec('azumarill', level=43.0, ivs=(4, 15, 13),
                     fast='BUBBLE', charged=['ICE_BEAM', 'PLAY_ROUGH'])
    with pytest.raises(ValueError):
        sandbox_url(1500, spec, other, (0, 0), [], level_cap=40)


def test_verify_url_reproduces_showcase_and_start_state():
    """Gating fixes 4+5 and the E1 gate: verify_url decodes the URL
    STRING (routing + dropdown indices + pinned spread + actions) and
    runs PvPoke's Battle.js. The GL Azumarill 0-0 PoGoDives line, as the
    current encoder emits it, must replay our engine's 690 / [48, 0] with
    EVERY scripted action executed; and an energy-segment URL must
    actually apply the start state (pre-fix: start_hp was silently
    clobbered -- a false green).

    History: until 2026-09-12 this test pinned the 2026-08-27 PUBLISHED
    link (pre-fix turn clock) at whatever PvPoke replayed it as (634 after
    the turn-system merge) -- i.e. it certified a replay in which 2 of 3
    scripted actions never fired. Engine-level (page=False) because the
    page's own double run drops this line's T15 Dive (446-class hasActed
    bug, see the Lapras test)."""
    url = ('https://pvpoke.com/battle/sandbox/1500/'
           'cramorant-26-5-15-13-4-4-1-1/azumarill-43-4-15-13-4-4-1-1/'
           '00/0-1-2/0-2-3/15.100000-20.110000-30.101000/')
    got = verify_url(url, page=False)
    assert round(got['score'][0]) == 690
    assert got['hp'] == [48, 0]
    assert got['shields'] == [0, 0]
    # Every scripted charged action must actually have fired: 3 scripted +
    # the auto-fired Gulp Missile = 4 charged uses in PvPoke's own useLog.
    fired = [u for u in got['useLog']
             if u['move'] in ('DIVE', 'FLY', 'ICE_BEAM', 'GULP_MISSILE_ARROKUDA')]
    assert [u['move'] for u in fired] == ['DIVE', 'ICE_BEAM',
                                          'GULP_MISSILE_ARROKUDA', 'FLY']
    # start-state grammar: identity control (full HP, zero energy) must
    # match the plain run exactly; a lowered start_hp must not.
    ident = verify_url(url.replace('/15.100000', '/126-191/0-0/15.100000'),
                       page=False)
    assert round(ident['score'][0]) == round(got['score'][0])
    hurt = verify_url(url.replace('/15.100000', '/60-191/0-0/15.100000'),
                      page=False)
    assert round(hurt['score'][0]) != round(got['score'][0])


def test_same_turn_charged_pair_shifts_one_turn_not_two():
    """Turn-clock rule (corrected 2026-09-12): Battle.js applies ONE
    post-charge cooldown per ROUND with a charged move (Battle.js:540), so
    a same-turn pair must shift later actions by +1, not +2. Fixture: UL
    Cramorant (15/15/15, Peck / Dive+Fly) vs Swampert (PvPoke default IVs,
    Mud Shot / Hydro Cannon+Earthquake), 0-0, pvpoke_dp both sides so both
    engines agree on the fight. Pre-fix the link replayed 815 / [99, 0]
    against the sim's 703 / [64, 0]."""
    from gopvpsim.battle import pvpoke_dp, simulate
    from cramorant_policy_lab import make_bp
    from gopvpsim.pokemon import pvpoke_default_ivs
    lv, a_, d_, s_ = pvpoke_default_ivs('Swampert', league='ultra')
    a = make_bp('Cramorant', 'ultra', False, 'PECK', ['DIVE', 'FLY'],
                ivs=(15, 15, 15))
    b = make_bp('Swampert', 'ultra', False, 'MUD_SHOT',
                ['HYDRO_CANNON', 'EARTHQUAKE'], ivs=(a_, d_, s_))
    a.reset_for_battle(0, b)
    b.reset_for_battle(0, a)
    r = simulate(a, b, charged_policy_0=pvpoke_dp, charged_policy_1=pvpoke_dp,
                 log=True)
    acts, _auto = timeline_to_actions(r, a, b)
    # Positive control on the fixture: it must contain a same-turn pair
    # with at least one later action, or this test exercises nothing.
    by_turn = {}
    for x in acts:
        by_turn.setdefault(x.turn, []).append(x)
    pairs = [t for t, xs in by_turn.items() if len(xs) == 2]
    assert pairs and max(x.turn for x in acts) > min(pairs), acts
    s0 = PokeSpec('cramorant', 'PECK', ['DIVE', 'FLY'], ivs=(15, 15, 15),
                  level=50.0)
    s1 = PokeSpec('swampert', 'MUD_SHOT', ['HYDRO_CANNON', 'EARTHQUAKE'],
                  ivs=(a_, d_, s_), level=lv)
    got = verify_url(sandbox_url(2500, s0, s1, (0, 0), acts), page=False)
    assert (round(got['score'][0]), got['hp']) == (
        r.pvpoke_score(0), r.hp_remaining)


# ---------------------------------------------------------------------------
# Cancelled charged decisions (KO-edge encoder gap, resolved 2026-08-27)
# ---------------------------------------------------------------------------

def _cramorant_lapras_ul_1_1():
    """The KO-edge reference cell: UL Cramorant (L50 15/15/15, PECK /
    Dive+Fly, PoGoDives tier) vs Lapras (L36 15/15/15, PSYWAVE /
    Sparkling Aria+Ice Beam), 1-1 shields. Cramorant's Fly KOs Lapras on
    turn 37 while Lapras has Sparkling Aria decided, so the CMP loser's
    charged move is cancelled."""
    from gopvpsim.battle import (pogodives_dp, pogodives_shield, pvpoke_dp,
                                 simulate)
    from cramorant_policy_lab import make_bp
    a = make_bp('Cramorant', 'ultra', False, 'PECK', ['DIVE', 'FLY'],
                ivs=(15, 15, 15))
    b = make_bp('Lapras', 'ultra', False, 'PSYWAVE',
                ['SPARKLING_ARIA', 'ICE_BEAM'], ivs=(15, 15, 15))
    a.reset_for_battle(1, b)
    b.reset_for_battle(1, a)
    r = simulate(a, b, charged_policy_0=pogodives_dp,
                 charged_policy_1=pvpoke_dp,
                 shield_policy_0=pogodives_shield, log=True)
    return a, b, r


def test_cancelled_charged_is_logged_only_under_log():
    """battle.py log_cancel: a charged move that was DECIDED and then
    cancelled leaves a timeline line, gated on log=True like every other
    timeline append. Pre-fix the cancel was silent, which is what left
    timeline_to_actions with nothing to encode (test below)."""
    from gopvpsim.battle import (pogodives_dp, pogodives_shield, pvpoke_dp,
                                 simulate)
    from cramorant_policy_lab import make_bp
    _a, _b, r = _cramorant_lapras_ul_1_1()
    assert r.pvpoke_score(0) == 662 and r.hp_remaining == [51, 0]
    cancels = [ln for ln in r.timeline if 'CANCELLED' in ln]
    assert cancels == ['T 37: Lapras Sparkling Aria CANCELLED (cmp_ko)'], (
        f'expected exactly the turn-37 CMP cancel, got {cancels}')
    # The wording is parsed by pvpoke_sandbox._CANCEL_RE and must stay
    # clear of every OTHER timeline consumer's key (see log_cancel's
    # comment): no " uses ", no U+2192, no "dmg".
    line, = cancels
    assert ' uses ' not in line and '→' not in line and 'dmg' not in line

    # log=False: same fight, no timeline at all.
    a = make_bp('Cramorant', 'ultra', False, 'PECK', ['DIVE', 'FLY'],
                ivs=(15, 15, 15))
    b = make_bp('Lapras', 'ultra', False, 'PSYWAVE',
                ['SPARKLING_ARIA', 'ICE_BEAM'], ivs=(15, 15, 15))
    a.reset_for_battle(1, b)
    b.reset_for_battle(1, a)
    quiet = simulate(a, b, charged_policy_0=pogodives_dp,
                     charged_policy_1=pvpoke_dp,
                     shield_policy_0=pogodives_shield, log=False)
    assert quiet.pvpoke_score(0) == 662, 'logging must not change the fight'
    assert not any('CANCELLED' in ln for ln in quiet.timeline)


def test_cancelled_charged_is_encoded_as_an_action():
    """KO-edge encoder gap: timeline_to_actions only emitted charged moves
    that RESOLVED, so the turn-37 Sparkling Aria left no action and
    PvPoke's sandbox threw Lapras' naturally-due Psywave instead --
    replaying a fight 2 damage different from ours (link read 656 / HP
    [49, 0] against the sim's 662 / HP [51, 0]).

    Encoder-level pin (pure Python, no node): the cancelled decision must
    be encoded as player 1's charged move 0 on turn 37. PvPoke cancels the
    same action for the same reason (Battle.js:462-490), so the link is a
    faithful replay; the round-trip through Battle.js is pinned by
    test_cancelled_charged_sandbox_replays_the_same_fight below."""
    a, b, r = _cramorant_lapras_ul_1_1()
    acts, auto = timeline_to_actions(r, a, b)
    tokens = [x.token() for x in acts]
    # Turn 41 in PvPoke's clock, not our 37: timeline_to_actions applies the
    # turn-clock correction (one turn per charged move already THROWN), so the
    # emitted token carries PvPoke's turn number. See that function's comment.
    assert '41.110000' in tokens, (
        f'the cancelled Sparkling Aria was not encoded: {tokens}')
    # ... alongside the Fly that caused the KO, on the same turn.
    assert '41.101000' in tokens, f'{tokens}'
    assert auto == [(26, 'Gulp Missile (Arrokuda)')], auto


def test_cancelled_charged_sandbox_replays_the_same_fight():
    """The publish gate, end to end through the real URL: the link built
    from timeline_to_actions' OWN output must make PvPoke's Battle.js
    reproduce the sim exactly (662, HP [51, 0], shields [0, 0]).

    Pre-fix the encoder emitted the action list without the turn-37
    Sparkling Aria and the same link read 656 / HP [49, 0] -- PvPoke
    threw Lapras' naturally-due Psywave on the KO turn instead. That
    exact pre-fix script is re-run below as a control, so this test
    fails if the fix regresses AND if the reference cell drifts."""
    from gopvpsim.pokemon import Pokemon
    a, b, r = _cramorant_lapras_ul_1_1()
    acts, _auto = timeline_to_actions(r, a, b)
    pa = Pokemon.at_best_level('Cramorant', 15, 15, 15, league='ultra')
    pb = Pokemon.at_best_level('Lapras', 15, 15, 15, league='ultra')
    s0 = PokeSpec('cramorant', level=pa.level, ivs=(15, 15, 15),
                  fast='PECK', charged=['DIVE', 'FLY'])
    s1 = PokeSpec('lapras', level=pb.level, ivs=(15, 15, 15),
                  fast='PSYWAVE', charged=['SPARKLING_ARIA', 'ICE_BEAM'])
    url = sandbox_url(2500, s0, s1, (1, 1), acts)
    # PAGE-level (what pvpoke.com displays) == the sim. Until PvPoke's
    # 2026-09-27 "Sandbox mode fix" (e87448291, which clears
    # previousTurnActions in Battle.start) the page's second run of a
    # sandbox link read 446 / HP [0, 24], a LOSS, and this test pinned that
    # value with a page=False engine-only split to isolate the encoder
    # (docs/pvpoke_bug_reports.md Report 9). The split went 2026-10-24 when
    # the page started replaying the single-run result.
    got = verify_url(url)
    assert (round(got['score'][0]), got['hp'], got['shields']) == (
        662, [51, 0], [0, 0]), (
        f'the link does not replay the sim (662 / [51, 0]): {url}')
    assert round(got['score'][0]) == r.pvpoke_score(0)

    # POSITIVE CONTROL: the replay must actually be driven by our action
    # script, not merely coincide with PvPoke's own AI. Corrupt one REAL
    # action (drop Cramorant's turn-25 Fly) and the replay must change.
    #
    # This replaces the old control, which dropped the CANCELLED action and
    # asserted the fight changed. That was true under the legacy clock (656 vs
    # 662) and is no longer: with the turn-clock correction in place the
    # cancelled action is inert for this cell -- the fight ends on the turn it
    # would have occupied. It is still encoded, because it costs nothing and
    # may matter in fights that continue past the cancellation, but asserting
    # that it changes THIS fight would now be asserting something false.
    dropped = url.replace('25.101100-', '')
    assert dropped != url, f'the turn-25 Fly is missing from {url}'
    without_fly = verify_url(dropped)
    assert (round(without_fly['score'][0]), without_fly['hp']) != (
        round(got['score'][0]), got['hp']), (
        'dropping a real action changed nothing -- the replay is not being '
        'driven by the action script at all')


def test_cancel_line_wording_change_is_a_hard_error():
    """Coupling guard: _CANCEL_RE is pinned to battle.py's wording, and a
    line that says CANCELLED but does not parse must raise rather than
    silently drop the action (the failure mode this whole fix removes)."""
    import types
    a, b, r = _cramorant_lapras_ul_1_1()
    broken = types.SimpleNamespace(timeline=[
        ln.replace('CANCELLED (cmp_ko)', 'CANCELLED (cmp_ko) [reworded]')
        if 'CANCELLED' in ln else ln
        for ln in r.timeline])
    with pytest.raises(ValueError, match='unparseable cancelled-charged'):
        timeline_to_actions(broken, a, b)


# ---------------------------------------------------------------------------
# X1 (PLAN2 4.3): events, batch mode, move-id links, @51 levels, stage check
# ---------------------------------------------------------------------------

def _dive_bp(species, fast, charged, shields, ivs, max_level=None):
    """(BattlePokemon as the dive sweep builds it, its PokeSpec)."""
    from deep_dive_lib.sweep import make_battle_pokemon
    from gopvpsim.pokemon import Pokemon
    kw = {'max_level': max_level} if max_level else {}
    bp = make_battle_pokemon(species, fast, charged, 'great', shields, *ivs,
                             **kw)
    lv = Pokemon.at_best_level(species, *ivs, league='great', **kw).level
    return bp, PokeSpec(species.lower(), fast, list(charged), ivs=tuple(ivs),
                        level=lv)


def test_batch_equals_one_at_a_time():
    """verify_urls (one node process, the driver's --batch mode) returns
    exactly what verify_url returns URL by URL, page and single-run; a bad
    URL yields an error dict on its own line instead of failing the batch
    (verify_url raises on the same URL). MEASURED at X1: 549 links in
    0.25 s batched (about 2,200 URLs/s) against 15.7 URLs/s one node per
    URL."""
    from pvpoke_sandbox import verify_urls
    base = ('https://pvpoke.com/battle/sandbox/1500/'
            'cramorant-26-5-15-13-4-4-1-1/azumarill-43-4-15-13-4-4-1-1/')
    urls = [base + '00/0-1-2/0-2-3/15.100000-20.110000-30.101000/',
            base + '12/0-1-2/0-2-3/15.100000-20.110000-30.101000/',
            base + '00/PECK-DIVE-FLY/BUBBLE-ICE_BEAM-PLAY_ROUGH/0/',
            base.replace('sandbox/', '') + '21/0-1-2/0-2-3/',
            'https://pvpoke.com/battle/sandbox/1500-40/cramorant/azumarill/'
            '00/0-1-2/0-2-3/0/',
            'https://pvpoke.com/battle/1500/nosuchmon/azumarill/00/0-1-2/'
            '0-2-3/']
    for page in (True, False):
        batch = verify_urls(urls, page=page)
        assert len(batch) == len(urls)
        for url, got in zip(urls, batch):
            try:
                one = verify_url(url, page=page)
            except ValueError as e:
                assert got['error'] and got['error'] in str(e), (url, got)
                continue
            assert got == one, url
        assert sum('error' in g for g in batch) == 2
    assert verify_urls([]) == []


def test_mirror_links_replay_through_pvpoke():
    """X1's point: mirrors get links. GL Cramorant vs Cramorant (missiles
    on both sides), PvPoke default IVs, all 9 starts, both seats on
    pvpoke_dp and both on pogodives_dp: timeline_to_actions (events route,
    no actors=) builds a link that replays our battle through PvPoke's
    Battle.js on every field replay_mismatches checks. Pre-X1 every one of
    these was refused (ValueError, mirror). MEASURED at X1 over 72 mirror
    cells (Malamar, Azumarill, Cramorant, Medicham): 72 of 72 verified."""
    from gopvpsim.battle import pogodives_dp, pvpoke_dp, simulate
    from gopvpsim.data import get_default_moveset
    from gopvpsim.pokemon import pvpoke_default_ivs
    from pvpoke_sandbox import replay_mismatches, verify_urls
    fast, charged = get_default_moveset('Cramorant', 'great')
    charged = list(charged)[:2]
    ivs = tuple(pvpoke_default_ivs('Cramorant', league='great')[1:])
    cells, urls = [], []
    for pol in (pvpoke_dp, pogodives_dp):
        for si in range(9):
            s0, s1 = divmod(si, 3)
            a, spec = _dive_bp('Cramorant', fast, charged, s0, ivs)
            b, _ = _dive_bp('Cramorant', fast, charged, s1, ivs)
            r = simulate(a, b, charged_policy_0=pol, charged_policy_1=pol,
                         log=True)
            acts, _auto = timeline_to_actions(r, a, b)
            urls.append(sandbox_url(1500, spec, spec, (s0, s1), acts))
            cells.append((r, a, b, acts))
    reps = verify_urls(urls)
    for (r, a, b, acts), rep, url in zip(cells, reps, urls):
        assert replay_mismatches(rep, r, a, b) == [], url
    assert sum({x.actor for x in c[3]} == {0, 1} for c in cells) >= 12
    assert len({c[0].pvpoke_score(0) for c in cells}) >= 4


def test_l51_pinned_level_links_replay():
    """Best-buddy (@51) spreads need no level-cap segment: the pinned
    level in the Pokemon segment carries 50.5 / 51 (Pokemon.setLevel
    raises that Pokemon's own cap). GL Medicham 15/3/0 at its cap-51 level
    50.5 vs four opponents, both seats pogodives_dp, all 9 starts: PvPoke
    runs the focal at 50.5 and every link replays our battle; the move-id
    form replays identically. MEASURED at X1: 306 of 306 such cells
    (Azumarill and Medicham at 50.5, 17 opponents each) verified."""
    from gopvpsim.battle import pogodives_dp, simulate
    from gopvpsim.data import get_default_moveset
    from gopvpsim.pokemon import pvpoke_default_ivs
    from pvpoke_sandbox import replay_mismatches, verify_urls
    fast, charged = get_default_moveset('Medicham', 'great')
    charged = list(charged)[:2]
    cells, urls, id_urls = [], [], []
    for opp in ('Azumarill', 'Registeel', 'Lickitung', 'Jellicent'):
        of, och = get_default_moveset(opp, 'great')
        och = list(och)[:2]
        oivs = tuple(pvpoke_default_ivs(opp, league='great')[1:])
        for si in range(9):
            s0, s1 = divmod(si, 3)
            a, s_a = _dive_bp('Medicham', fast, charged, s0, (15, 3, 0),
                              max_level=51)
            b, s_b = _dive_bp(opp, of, och, s1, oivs)
            assert s_a.level == 50.5
            r = simulate(a, b, charged_policy_0=pogodives_dp,
                         charged_policy_1=pogodives_dp, log=True)
            acts, _auto = timeline_to_actions(r, a, b,
                                              partial_buffs='assume_none')
            urls.append(sandbox_url(1500, s_a, s_b, (s0, s1), acts))
            id_urls.append(sandbox_url(1500, s_a, s_b, (s0, s1), acts,
                                       move_ids=True))
            cells.append((r, a, b))
    reps, id_reps = verify_urls(urls), verify_urls(id_urls)
    for (r, a, b), rep, rep_id, url in zip(cells, reps, id_reps, urls):
        assert float(rep['level'][0]) == 50.5, url
        assert replay_mismatches(rep, r, a, b) == [], url
        assert {k: rep_id[k] for k in ('score', 'hp', 'finalStatBuffs',
                                       'firstRun')} == {
            k: rep[k] for k in ('score', 'hp', 'finalStatBuffs',
                                'firstRun')}, url


def test_assume_none_needs_the_stage_check():
    """partial_buffs='assume_none' scripts a partial-chance buff move with
    buffs digit 0, so the buff never lands in the sandbox; our engine's
    deterministic meter can land it. GL Octillery (Octazooka, 50% chance)
    vs Registeel 2-0, both seats pvpoke_dp: our second Octazooka drops
    Registeel's Attack by 2 and the battle ends with the same score and HP
    either way, so a score/HP-only gate (the showcase rule) accepts a link
    that replays a different battle. replay_mismatches rejects it on the
    final stat stages alone. MEASURED at X1 (four partial-buff focals x 10
    opponents x 9 starts): 59 of 360 links rejected, 31 of them on the
    stages alone."""
    from gopvpsim.battle import pvpoke_dp, simulate
    from gopvpsim.data import get_default_moveset
    from gopvpsim.pokemon import pvpoke_default_ivs
    from pvpoke_sandbox import replay_mismatches
    ivs = tuple(pvpoke_default_ivs('Octillery', league='great')[1:])
    a, s_a = _dive_bp('Octillery', 'WATER_GUN', ['OCTAZOOKA', 'AURORA_BEAM'],
                      2, ivs)
    of, och = get_default_moveset('Registeel', 'great')
    oivs = tuple(pvpoke_default_ivs('Registeel', league='great')[1:])
    b, s_b = _dive_bp('Registeel', of, list(och)[:2], 0, oivs)
    r = simulate(a, b, charged_policy_0=pvpoke_dp, charged_policy_1=pvpoke_dp,
                 log=True)
    with pytest.raises(ValueError, match='partial-chance'):
        timeline_to_actions(r, a, b)
    acts, _ = timeline_to_actions(r, a, b, partial_buffs='assume_none')
    url = sandbox_url(1500, s_a, s_b, (2, 0), acts)
    rep = verify_url(url)
    # the score/HP-only rule passes ...
    assert (round(rep['score'][0]), rep['hp'], rep['firstRun']['hp']) == (
        r.pvpoke_score(0), r.hp_remaining, r.hp_remaining), url
    # ... the stage check does not
    assert [b.atk_stage, b.def_stage] == [-2, 0]
    got = replay_mismatches(rep, r, a, b)
    assert len(got) == 1 and got[0].startswith('finalStatBuffs'), got
