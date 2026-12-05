"""simulate()'s early wait vs the every-call path, on pairs with a
self-debuffing charged move.

Below its cheapest charged move a side's pvpoke_dp decision is always "fast
move", so simulate() skips the call (and steps whole quiet stretches at
once) where the skipped call would leave no state a later decision reads.
For a pair with a self-debuffing move that holds only on turns where every
such move's ``_cached_damage`` memo is already fresh (``_sd_memos_fresh``);
``_form_wait_below`` applies that rule to pairs with and without a form
change alike.

This is a pure differential inside one checkout: ``debug=True`` turns the
wait off everywhere (simulate()'s hoist via ``log``, pvpoke_dp's own early
return via ``_policy_debug``), so every decision is a real pvpoke_dp call.
The two runs must agree on every outcome field for every shield cell, bait
and no-bait.

Until the 2026-12-03 widening, a form-changer pair with a self-debuffing
move on either side never waited past the opening (0 memo-checked waits on
form-changer pairs; see ``test_wait_reaches_self_debuff_pairs``).

Also here, for the other shortcuts the 2026-12 auto-optimize search added
to the battle loop and that had no direct test:

- the same differential over every other pair class (plain, form changer
  vs plain, Minior), with the fast side run the way a sweep worker runs it:
  one pair reused across the 9 shield cells from a shared opening;
- Minior (form changes on hp and at battle start) never takes the wait;
- the bait probe's contract: a bait battle whose probe flag stays False is
  the battle the no-bait policy fights.

BROAD_PAIRS also carries pairs where pvpoke_dp's early self-buff throw
(pvpoke a8d512b52) fires, so every differential here covers that branch
(test_broad_pairs_reach_the_early_self_buff_throw); before they were
added, none of the 4,500 battles above fired it.
"""
import functools
import sys

import pytest

from gopvpsim import battle
from gopvpsim.battle import BattlePokemon, pvpoke_dp, simulate
from gopvpsim.data import get_default_moveset
from gopvpsim.moves import get_moves
from gopvpsim.pokemon import LEAGUE_CAPS, Pokemon

LEAGUE = 'great'
SHIELD_CELLS = [(a, b) for a in (0, 1, 2) for b in (0, 1, 2)]
POLICIES = {'bait': pvpoke_dp,
            'nobait': functools.partial(pvpoke_dp, bait_shields=False)}

# Form changers whose form only a charged move changes (the ones the wait
# admits), and opponents whose default Great League moveset carries a
# self-debuffing charged move (checked in the non-triviality test).
FORM_CHANGERS = ['Aegislash (Shield)', 'Mimikyu', 'Cramorant',
                 'Morpeko (Full Belly)']
SELF_DEBUFFERS = ['Malamar', 'Talonflame', 'Skarmory', 'Kommo-o',
                  'Electrode (Hisuian)', 'Deoxys (Defense)', 'Torkoal',
                  'Pangoro']
PLAIN = ['Azumarill', 'Tinkaton', 'Lapras']
IVS = [(0, 15, 15), (4, 12, 9)]

# (focal, opponent): form changer vs self-debuffer in both seats, and
# ordinary pairs with a self-debuffer on one or both sides.
PAIRS = ([(f, o) for f in FORM_CHANGERS for o in SELF_DEBUFFERS]
         + [(o, f) for f in FORM_CHANGERS for o in SELF_DEBUFFERS[:4]]
         + [(p, o) for p in PLAIN for o in SELF_DEBUFFERS]
         + [(SELF_DEBUFFERS[i], SELF_DEBUFFERS[i + 1])
            for i in range(len(SELF_DEBUFFERS) - 1)])


def _build(species, ivs, shields):
    fast_db, charged_db = get_moves()
    fast, charged = get_default_moveset(species, LEAGUE, shadow=False)
    pk = Pokemon.at_best_level(species, *ivs, league=LEAGUE)
    return BattlePokemon.from_pokemon(
        pk, dict(fast_db[fast]), [dict(charged_db[c]) for c in charged],
        shields=shields, league_cp=LEAGUE_CAPS[LEAGUE])


def _outcome(r, p0, p1):
    return (r.winner, r.pvpoke_score(0), r.pvpoke_score(1), r.turns,
            tuple(r.hp_remaining), tuple(r.energy_remaining),
            tuple(r.shields_remaining),
            p0.atk_stage, p0.def_stage, p1.atk_stage, p1.def_stage,
            p0._form_idx, p1._form_idx)


# Every other pair class: plain, form changer vs plain (both seats), form
# changer mirror-ish, Minior, whose form changes need no charged move, and
# pairs where the early self-buff throw fires (Chilling Water, Icy Wind and
# Trailblaze users; Mimikyu in both seats for the form-change wait).
MINIOR = 'Minior (Core)'
EARLY_BUFF_PAIRS = [('Florges', 'Dunsparce'), ('Seismitoad', 'Umbreon'),
                    ('Seismitoad', 'Mimikyu'), ('Mimikyu', 'Seismitoad'),
                    ('Ninetales (Alolan)', 'Dunsparce'),
                    ('Furret', 'Vigoroth')]
BROAD_PAIRS = ([(f, p) for f in FORM_CHANGERS for p in PLAIN]
               + [(p, f) for f in FORM_CHANGERS for p in PLAIN]
               + [(a, b) for a in PLAIN for b in PLAIN]
               + [('Aegislash (Shield)', 'Cramorant'), ('Mimikyu', 'Morpeko (Full Belly)')]
               + [(MINIOR, o) for o in PLAIN + SELF_DEBUFFERS[:3]]
               + [(o, MINIOR) for o in PLAIN + FORM_CHANGERS[:2]]
               + EARLY_BUFF_PAIRS)


def _fights_reused(pairs):
    """The sweep worker's way: one pair per (matchup, IVs, policy), reset
    between the 9 cells, all starting from one shared opening."""
    out = {}
    for f, o in pairs:
        for ivs in IVS:
            for pol in POLICIES:
                p0, p1 = _build(f, ivs, 0), _build(o, ivs[::-1], 0)
                opening = {}
                for cell in SHIELD_CELLS:
                    p0.reset_for_battle(cell[0], opponent=p1)
                    p1.reset_for_battle(cell[1], opponent=p0)
                    r = simulate(p0, p1, charged_policy_0=POLICIES[pol],
                                 charged_policy_1=pvpoke_dp, opening=opening)
                    out[(f, o, ivs, cell, pol)] = _outcome(r, p0, p1)
    return out


def _fight(focal, opp, ivs, cell, policy, every_call):
    p0 = _build(focal, ivs, cell[0])
    p1 = _build(opp, ivs[::-1], cell[1])
    r = simulate(p0, p1, charged_policy_0=POLICIES[policy],
                 charged_policy_1=pvpoke_dp, debug=every_call)
    return _outcome(r, p0, p1)


def _all_fights(every_call, pairs=PAIRS):
    return {(f, o, ivs, cell, pol): _fight(f, o, ivs, cell, pol, every_call)
            for f, o in pairs for ivs in IVS for cell in SHIELD_CELLS
            for pol in POLICIES}


@pytest.fixture
def spies(monkeypatch):
    """Counters: memo-checked waits that armed, split by whether the pair
    has a form change, and turnsToLive calls (one per pvpoke_dp call that
    gets past its early return)."""
    n = {'armed_sd_form': 0, 'armed_sd_plain': 0, 'ttl': 0}
    real_below = battle._form_wait_below
    real_ttl = battle._calc_turns_to_live

    def below(p0, p1):
        r = real_below(p0, p1)
        if (r[0] >= 0 and (p0.energy < r[0] or p1.energy < r[1])
                and not (p0._dp_init_cache['form_wait_ok']
                         and p1._dp_init_cache['form_wait_ok'])):
            form = p0._form_change is not None or p1._form_change is not None
            n['armed_sd_form' if form else 'armed_sd_plain'] += 1
        return r

    def ttl(*a, **k):
        n['ttl'] += 1
        return real_ttl(*a, **k)

    monkeypatch.setattr(battle, '_form_wait_below', below)
    monkeypatch.setattr(battle, '_calc_turns_to_live', ttl)
    return n


def test_self_debuffers_carry_a_self_debuffing_move():
    """The pair list aims at self-debuffing moves; a rankings refresh that
    moves a default moveset must not hollow it out silently."""
    _fast_db, charged_db = get_moves()
    have = [s for s in SELF_DEBUFFERS
            if any(charged_db[c].get('selfDebuffing')
                   for c in get_default_moveset(s, LEAGUE, shadow=False)[1])]
    assert len(have) >= 6, have   # 8 of 8 on 2026-12-03


def test_early_wait_matches_every_call(spies):
    fast = _all_fights(every_call=False)
    ttl_fast = spies['ttl']
    spies['ttl'] = 0
    armed = (spies['armed_sd_form'], spies['armed_sd_plain'])
    slow = _all_fights(every_call=True)
    ttl_slow = spies['ttl']

    # The reference run really made the calls the fast run skipped, and
    # never armed the wait.
    assert (spies['armed_sd_form'], spies['armed_sd_plain']) == armed
    assert ttl_slow > ttl_fast * 1.2, (ttl_fast, ttl_slow)

    bad = [(k, fast[k], slow[k]) for k in fast if fast[k] != slow[k]]
    assert not bad, (
        f"{len(bad)} of {len(fast)} battles differ between the early wait "
        f"and the every-call path; first 3 as (key, wait, every-call):\n"
        + "\n".join(map(str, bad[:3])))
    assert len({v[0] for v in fast.values()}) > 1   # both winners occur


def test_wait_reaches_self_debuff_pairs(spies):
    """The memo-checked wait arms on form-changer pairs (0 before the
    2026-12-03 widening) and on ordinary pairs, which take the same path
    (also 0 through _form_wait_below before the merge)."""
    _all_fights(every_call=False)
    assert spies['armed_sd_form'] >= 500, spies
    assert spies['armed_sd_plain'] >= 500, spies


def _shadow_counts(monkeypatch, fault_site=None):
    """Run every fight with the wait on; at each turn the wait arms, make
    each skipped pvpoke_dp call for real (bait and no-bait) and count the
    ones that return a move or change a self-debuffing move's memo. Memos
    are restored after each call, so the battles themselves are unchanged.

    With ``fault_site`` set to '_form_wait_below' (simulate()'s wait) or
    'pvpoke_dp' (its own early return), _sd_memos_fresh answers True when
    called from that function only: the freshness clause removed at that
    one site. The shadow calls always see the real check, so the reference
    they give is not touched by the fault; at the pvpoke_dp site they are
    made for the call the fault is about to cut short."""
    n = {'calls': 0, 'returned_move': 0, 'sd_memo_changed': 0, 'faulted': 0}
    real_below = battle._form_wait_below
    real_fresh = battle._sd_memos_fresh
    busy = [False]

    def shadow(p0, p1, sides):
        busy[0] = True
        try:
            for me, opp in sides:
                for bait in (True, False):
                    cms = [cm for p in (p0, p1) for cm in p.charged_moves]
                    before = [cm.get('_cached_damage') for cm in cms]
                    out = pvpoke_dp(me, opp, bait_shields=bait)
                    n['calls'] += 1
                    n['returned_move'] += out is not None
                    n['sd_memo_changed'] += any(
                        cm.get('selfDebuffing')
                        and cm.get('_cached_damage') != v
                        for cm, v in zip(cms, before))
                    for cm, v in zip(cms, before):
                        cm['_cached_damage'] = v
        finally:
            busy[0] = False

    def below(p0, p1):
        r = real_below(p0, p1)
        if busy[0] or r[0] < 0:
            return r
        shadow(p0, p1, [(me, opp) for me, opp, thr
                        in ((p0, p1, r[0]), (p1, p0, r[1]))
                        if me.energy < thr])
        return r

    def fresh(p0, p1):
        ok = real_fresh(p0, p1)
        if (ok or busy[0]
                or sys._getframe(1).f_code.co_name != fault_site):
            return ok
        n['faulted'] += 1
        if fault_site == 'pvpoke_dp':
            shadow(p0, p1, [(p0, p1)])   # (attacker, defender)
        return True

    monkeypatch.setattr(battle, '_form_wait_below', below)
    monkeypatch.setattr(battle, '_sd_memos_fresh', fresh)
    _all_fights(every_call=False)
    return n


def test_skipped_calls_are_no_ops(monkeypatch):
    """What the wait's safety rests on, checked directly: a skipped call
    would have returned no move and left every self-debuffing move's memo
    (the one value bandaid[866] reads later) as it was."""
    n = _shadow_counts(monkeypatch)
    assert n['calls'] >= 10_000, n
    assert n['returned_move'] == 0, n
    assert n['sd_memo_changed'] == 0, n


@pytest.mark.parametrize('site', ['_form_wait_below', 'pvpoke_dp'])
def test_memo_freshness_check_is_load_bearing(monkeypatch, site):
    """Positive control for the test above: without _sd_memos_fresh at
    either site the wait skips calls that would have rewritten a stale
    memo. 'faulted' >= 1 also pins that the site still reads the check
    (a clause dropped from the source leaves nothing to fault)."""
    n = _shadow_counts(monkeypatch, fault_site=site)
    assert n['faulted'] >= 1, n
    assert n['returned_move'] == 0, n
    # 139 of 1235 faulted waits / 741 of 2185 faulted returns on 2026-12-05
    assert n['sd_memo_changed'] >= 1, n


def test_reused_pair_with_shared_opening_matches_every_call(spies):
    """Every pair class, fast side run as a sweep worker runs it."""
    pairs = PAIRS + BROAD_PAIRS
    fast = _fights_reused(pairs)
    ttl_fast = spies['ttl']
    spies['ttl'] = 0
    slow = _all_fights(every_call=True, pairs=pairs)
    assert spies['ttl'] > ttl_fast * 1.5, (ttl_fast, spies['ttl'])
    bad = [(k, fast[k], slow[k]) for k in fast if fast[k] != slow[k]]
    assert not bad, (
        f"{len(bad)} of {len(fast)} battles differ between a reused pair "
        f"with a shared opening and fresh every-call battles; first 3 as "
        f"(key, reused, every-call):\n" + "\n".join(map(str, bad[:3])))


def test_broad_pairs_reach_the_early_self_buff_throw():
    """Non-triviality for the differentials above: the early self-buff
    throw really fires in their population, on both seats' policies and
    on a form-changer pair."""
    fired = {}
    for f, o in EARLY_BUFF_PAIRS:
        for ivs in IVS:
            for cell in SHIELD_CELLS:
                for pol in POLICIES:
                    p0, p1 = _build(f, ivs, cell[0]), _build(o, ivs[::-1], cell[1])
                    r = simulate(p0, p1, charged_policy_0=POLICIES[pol],
                                 charged_policy_1=pvpoke_dp, debug=True)
                    n = sum('DP[self_buff_early]' in x for x in r.timeline)
                    fired[(f, o, pol)] = fired.get((f, o, pol), 0) + (n > 0)
    total = sum(fired.values())
    assert total >= 100, fired   # 171 of 216 battles on 2026-12-05
    assert fired[('Seismitoad', 'Mimikyu', 'nobait')] >= 1, fired
    assert fired[('Mimikyu', 'Seismitoad', 'bait')] >= 1, fired


def test_minior_never_takes_the_wait(spies):
    """Minior's form changes on hp and at battle start, so fast damage can
    change form mid-stretch: the wait must stay off (its exactness
    argument assumes only a charged move changes form)."""
    pairs = [p for p in BROAD_PAIRS if MINIOR in p]
    assert len(pairs) >= 8
    _fights_reused(pairs)
    ttl_fast = spies['ttl']
    spies['ttl'] = 0
    _all_fights(every_call=True, pairs=pairs)
    assert ttl_fast == spies['ttl'] > 1000, (ttl_fast, spies['ttl'])


def test_bait_probe_false_means_no_bait_fights_the_same():
    """The no-bait sweep copies its bait twin's cell when the bait probe's
    flag stays False (deep_dive_lib.sweep._sweep_chunk). Contract: such a
    battle equals a fresh no-bait battle; and the flag is neither always
    set nor set only where nothing differs."""
    kept = flagged = flagged_differs = 0
    bad = []
    for f, o in PAIRS + BROAD_PAIRS:
        for cell in SHIELD_CELLS:
            ivs = IVS[0]
            p0, p1 = _build(f, ivs, cell[0]), _build(o, ivs[::-1], cell[1])
            probe = [p0, False, True]
            battle._BAIT_PROBE = probe
            try:
                r = simulate(p0, p1, charged_policy_0=pvpoke_dp,
                             charged_policy_1=pvpoke_dp)
            finally:
                battle._BAIT_PROBE = None
            bait = _outcome(r, p0, p1)
            nobait = _fight(f, o, ivs, cell, 'nobait', every_call=True)
            if probe[1]:
                flagged += 1
                flagged_differs += bait != nobait
            else:
                kept += 1
                if bait != nobait:
                    bad.append(((f, o, cell), bait, nobait))
    assert not bad, (
        f"{len(bad)} unflagged bait battles differ from no-bait; first 3 "
        f"as (key, bait, no-bait):\n" + "\n".join(map(str, bad[:3])))
    assert kept >= 100 and flagged >= 100, (kept, flagged)
    assert flagged_differs >= 20, flagged_differs
