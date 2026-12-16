"""The "PoGoDives strat" overlay (tier 3): per-side semantics, the
non-Cramorant fallback invariant, and the adaptive tank rule.

Design: docs/cramorant_policy_plan.md; evidence:
docs/validations/cramorant_policy_lab_2026_08_24.md. The overlay is a
marker on the policy callables -- simulate() sets each side's
`_pogodives` flag at battle start, and the Cramorant-gated rules read
the DECIDING side's flag (dive gate: the attacker; tank rule: the
shield-deciding defender, in both the actual decision and would_shield's
model).

FAILING-FIRST RECORD: against the pre-overlay tree these tests fail on
import (`pogodives_dp` does not exist).
"""
import functools

import pytest

from gopvpsim.battle import (
    _has_pogodives_marker,
    pogodives_dp,
    pogodives_shield,
    pvpoke_dp,
    pvpoke_simulate_shield,
    simulate,
    would_shield,
)

from .test_battle import _extract_battle_log, _make_battle_pokemon, make_bp, \
    make_charged, make_fast


def _pair(spec1, spec2, s1, s2):
    sp, fast, charged, ivs = spec1
    a = _make_battle_pokemon(sp, fast, charged, 'great', s1, *ivs)
    sp, fast, charged, ivs = spec2
    b = _make_battle_pokemon(sp, fast, charged, 'great', s2, *ivs)
    return a, b


# Non-Cramorant pairs -- includes an Aegislash pair on purpose: it is in
# the port's MIGRATION predicate family but is NOT a pogodives case, so
# it must alias too.
_FALLBACK_PAIRS = [
    (('Azumarill', 'BUBBLE', ['ICE_BEAM', 'PLAY_ROUGH'], (4, 15, 13)),
     ('Medicham', 'COUNTER', ['DYNAMIC_PUNCH', 'ICE_PUNCH'], (7, 15, 14))),
    (('Registeel', 'LOCK_ON', ['FLASH_CANNON', 'FOCUS_BLAST'], (15, 15, 15)),
     ('Lickitung', 'LICK', ['BODY_SLAM', 'POWER_WHIP'], (8, 15, 14))),
    (('Aegislash (Shield)', 'AEGISLASH_CHARGE_PSYCHO_CUT',
      ['SHADOW_BALL', 'GYRO_BALL'], (0, 15, 15)),
     ('Azumarill', 'BUBBLE', ['ICE_BEAM', 'PLAY_ROUGH'], (4, 15, 13))),
]


@pytest.mark.parametrize("pair_idx", range(len(_FALLBACK_PAIRS)))
def test_fallback_invariant_non_cramorant_pairs(pair_idx, monkeypatch):
    """The fallback invariant, as it stands with universal rule U1
    (tests/test_strat_threat_override.py): with no Cramorant on either
    side, a battle in which U1 never throws for either side is
    byte-identical to PvPoke-default -- score, winner, and full timeline
    -- across all 9 shield cells and both bait modes. (Before U1 this
    held for EVERY non-Cramorant battle; U1 legitimately changes the
    battles where it throws, e.g. pair 1 1v0 bait on: 772 -> 704 when
    Lickitung throws instead of fainting holding Body Slam.) Cells where
    U1 threw are skipped here; U1's own behaviour is pinned in
    tests/test_strat_threat_override.py."""
    import gopvpsim.battle as B
    fired = []
    real = B._strat_threat_override

    def spy(attacker, defender):
        idx = real(attacker, defender)
        if idx is not None:
            fired.append(attacker.species)
        return idx

    monkeypatch.setattr(B, '_strat_threat_override', spy)
    spec1, spec2 = _FALLBACK_PAIRS[pair_idx]
    n_same = 0
    for bait in (True, False):
        pv_charged = (pvpoke_dp if bait
                      else functools.partial(pvpoke_dp, bait_shields=False))
        pg_charged = (pogodives_dp if bait
                      else functools.partial(pogodives_dp, bait_shields=False))
        for s1 in (0, 1, 2):
            for s2 in (0, 1, 2):
                a, b = _pair(spec1, spec2, s1, s2)
                ref = simulate(a, b, charged_policy_0=pv_charged,
                               charged_policy_1=pv_charged, log=True)
                assert not fired, "U1 ran under pvpoke_dp"
                a, b = _pair(spec1, spec2, s1, s2)
                got = simulate(a, b, charged_policy_0=pg_charged,
                               charged_policy_1=pg_charged,
                               shield_policy_0=pogodives_shield,
                               shield_policy_1=pogodives_shield, log=True)
                if fired:
                    fired.clear()
                    continue
                n_same += 1
                assert got.timeline, "empty timeline: trivial comparison"
                assert (got.pvpoke_score(0), got.winner, got.timeline) == \
                       (ref.pvpoke_score(0), ref.winner, ref.timeline), (
                    f"pair {pair_idx} {s1}v{s2} bait={bait}: pogodives "
                    f"diverged on a non-Cramorant battle where U1 never threw")
    # Non-trivial: most cells are U1-free (measured at the U1 commit:
    # 18, 14, 18 of 18 for pairs 0, 1, 2).
    assert n_same >= 12, n_same


def test_marker_detection():
    assert _has_pogodives_marker(pogodives_dp)
    assert _has_pogodives_marker(pogodives_shield)
    assert _has_pogodives_marker(
        functools.partial(pogodives_dp, bait_shields=False))
    assert not _has_pogodives_marker(pvpoke_dp)
    assert not _has_pogodives_marker(pvpoke_simulate_shield)
    assert not _has_pogodives_marker(
        functools.partial(pvpoke_dp, bait_shields=False))


def test_simulate_marks_per_side_and_clears():
    """simulate() sets each side's flag from ITS OWN policies before any
    decision, and re-derives (clears) on reuse under plain policies."""
    cram1 = _make_battle_pokemon('Cramorant', 'PECK', ['DIVE', 'HYDRO_PUMP'],
                                 'great', 1, 5, 15, 15)
    # Not a Cramorant opponent: the mirror has no sheet
    # (test_sheet_is_off_in_the_mirror).
    cram2 = _make_battle_pokemon('Registeel', 'LOCK_ON',
                                 ['FLASH_CANNON', 'FOCUS_BLAST'],
                                 'great', 1, 15, 15, 15)
    simulate(cram1, cram2, charged_policy_0=pogodives_dp,
             charged_policy_1=pvpoke_dp)
    assert cram1._pogodives is True
    assert cram2._pogodives is False
    # Reuse the same objects under plain policies: flags must clear.
    cram1.reset_for_battle(1, cram2)
    cram2.reset_for_battle(1, cram1)
    simulate(cram1, cram2, charged_policy_0=pvpoke_dp,
             charged_policy_1=pvpoke_dp)
    assert cram1._pogodives is False
    assert cram2._pogodives is False


def test_adaptive_tank_rule_three_way():
    """The adaptive rule discriminates: with a hit in the window where
    1.4 tanks but 2.2 shields, a pogodives prey-holder TANKS at even HP
    (lead 0 < 0.40) and SHIELDS once clearly ahead (lead > 0.40), while
    a plain prey-holder always shields it."""
    def setup(striker_hp_frac=1.0):
        cram = _make_battle_pokemon('Cramorant', 'PECK',
                                    ['DIVE', 'HYDRO_PUMP'],
                                    'great', 2, 5, 15, 15)
        striker = make_bp(atk=110.0, hp=200,
                          fast=make_fast(power=10, energy_gain=5),
                          charged=[make_charged(power=95, energy=45)])
        striker.hp = int(striker.max_hp * striker_hp_frac)
        cram.change_form(striker, 1)              # Gulping
        mv = striker.charged_moves[0]
        dmg = striker.charged_move_damage(mv, cram)
        # The discriminating window: 1.4 tanks it, 2.2 shields it.
        assert dmg * 1.4 < cram.hp <= dmg * 2.2, (
            f'setup drift: dmg={dmg} hp={cram.hp} is outside the window')
        return cram, striker, mv

    # Plain PvPoke prey-holder: shields (2.2 threshold).
    cram, striker, mv = setup()
    assert pvpoke_simulate_shield(striker, cram, mv) is True
    assert would_shield(striker, cram, mv) is True

    # PoGoDives at even HP (lead 0): tanks (1.4 threshold), in both the
    # actual decision and the model. Since the start-scenario sheet
    # (2026-08-26) the tank rule row is selected by _start_shields;
    # (1, 1) is a 'lead'-rule row with the default 1.4 aggressive.
    cram, striker, mv = setup()
    cram._pogodives = True
    cram._start_shields = (1, 1)
    assert pvpoke_simulate_shield(striker, cram, mv) is False
    assert would_shield(striker, cram, mv) is False

    # PoGoDives clearly ahead (striker at 30% -> lead 0.7 > 0.40):
    # back to conservative -- shields.
    cram, striker, mv = setup(striker_hp_frac=0.30)
    cram._pogodives = True
    cram._start_shields = (1, 1)
    assert pvpoke_simulate_shield(striker, cram, mv) is True
    assert would_shield(striker, cram, mv) is True


def test_dive_gate_reads_attacker_tier():
    """Vs Azumarill the PvPoke gate blocks the dive (Fly dpe ratio >=
    1.5) while the pogodives 3.0 gate fires it -- keyed on the ATTACKER's
    flag only."""
    azu = _make_battle_pokemon('Azumarill', 'BUBBLE',
                               ['ICE_BEAM', 'PLAY_ROUGH'], 'great', 1, 4, 15, 13)
    cram = _make_battle_pokemon('Cramorant', 'PECK', ['DIVE', 'FLY'],
                                'great', 1, 5, 15, 15)
    cram.energy = 40
    azu.cooldown = 1
    dive_idx = next(i for i, m in enumerate(cram.charged_moves)
                    if m['moveId'] == 'DIVE')
    assert pvpoke_dp(cram, azu) != dive_idx      # PvPoke tier: no dive
    cram._pogodives = True
    # Sheet row (1, 1) has gate 'always' -> the plain 3.0 gate.
    cram._start_shields = (1, 1)
    cram._dp_cache = None                        # decision-state reset
    assert pvpoke_dp(cram, azu) == dive_idx      # pogodives tier: dives

# ---------------------------------------------------------------------------
# Cache key normalization (sweep_cache)
# ---------------------------------------------------------------------------

def test_cache_policy_normalization_and_key_compat():
    """(a) The base tier adds NO column-key field -- byte-compat with
    every existing cached column; (b) pogodives stays distinct for EVERY
    pair: universal rule U1 can change any pair's battles, so the old
    Cramorant-prefix aliasing is gone (positive control:
    tests/test_strat_threat_override.py, Registeel vs Lickitung); (c)
    unknown tiers never alias (fail-safe); (d) the pogodives tier's column
    tag is 'pogodives_both' (both seats on the strat), so a column written
    under the old 'pogodives' tag (opponent on pvpoke_dp; sweep.py is
    outside the engine hash) has another key and file and is never
    served. Pre-fix: the tag was 'pogodives', the old columns' key."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
    import sweep_cache as swc

    legacy = swc.column_key_fields('Azumarill', False, (4, 15, 13), 25.0,
                                   'BUBBLE', ['ICE_BEAM'])
    base = swc.column_key_fields('Azumarill', False, (4, 15, 13), 25.0,
                                 'BUBBLE', ['ICE_BEAM'], policy='pvpoke')
    assert base == legacy and 'policy' not in base
    pg = swc.column_key_fields('Azumarill', False, (4, 15, 13), 25.0,
                               'BUBBLE', ['ICE_BEAM'], policy='pogodives')
    assert pg['policy'] == 'pogodives'
    assert {k: v for k, v in pg.items() if k != 'policy'} == legacy

    norm = swc.normalize_policy_for_pair
    assert norm('pogodives', 'Azumarill', 'Medicham') == 'pogodives_both'  # U1
    assert norm('pogodives', 'Cramorant', 'Azumarill') == 'pogodives_both'
    assert norm('pogodives', 'Azumarill',
                'Cramorant (Gulping)') == 'pogodives_both'
    assert norm('pvpoke', 'Cramorant', 'Azumarill') == 'pvpoke'
    assert norm(None, 'Cramorant', 'Azumarill') == 'pvpoke'
    assert norm('sometier', 'Azumarill', 'Medicham') == 'sometier'  # fail-safe

    # (d) The strat column key the sweep builds vs the old one.
    new = swc.column_key_fields('Azumarill', False, (4, 15, 13), 25.0,
                                'BUBBLE', ['ICE_BEAM'],
                                policy=norm('pogodives', 'Medicham',
                                            'Azumarill'))
    assert new['policy'] == 'pogodives_both'
    assert new != pg and new != legacy
    assert {k: v for k, v in new.items() if k != 'policy'} == legacy
    # The column file name is this key's hash (SweepCache._col_path).
    assert len({swc._key_hash(c) for c in (legacy, pg, new)}) == 3


def test_sweep_policy_tier_aliasing_and_liveness(tmp_path, monkeypatch):
    """End-to-end cache semantics of the strategy tier through iv_sweep:
    (a) a NON-Cramorant focal swept under the pogodives tier gets its own
    columns (re-simmed: rule U1 makes the tier differ for any pair, so it
    no longer aliases to the base tier); (b) a Cramorant focal under
    pogodives gets DISTINCT columns (re-simmed) and genuinely different
    scores."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
    import sweep_cache as swc
    from deep_dive_lib.sweep import iv_sweep
    monkeypatch.setattr(swc, 'CACHE_DIR', tmp_path)

    opp = ['Medicham']
    movesets = [('COUNTER', ['DYNAMIC_PUNCH', 'ICE_PUNCH'])]
    scen = [(1, 1)]

    # (a) Non-Cramorant focal: base-tier sweep populates the cache...
    r1 = iv_sweep('Azumarill', 'BUBBLE', ['ICE_BEAM', 'PLAY_ROUGH'],
                  'great', False, opp, movesets, scen,
                  opp_iv_mode='pvpoke', use_sweep_cache=True)
    assert r1[1] > 0
    # ...and the pogodives-tier sweep does NOT read them (no aliasing).
    r2 = iv_sweep('Azumarill', 'BUBBLE', ['ICE_BEAM', 'PLAY_ROUGH'],
                  'great', False, opp, movesets, scen,
                  opp_iv_mode='pvpoke:pogodives', use_sweep_cache=True)
    assert r2[1] > 0, 'non-Cram pogodives sweep served from base tier'

    # (b) Cramorant focal: the tiers are distinct columns AND distinct
    # results.
    c1 = iv_sweep('Cramorant', 'PECK', ['DIVE', 'FLY'],
                  'great', False, opp, movesets, scen,
                  opp_iv_mode='pvpoke', use_sweep_cache=True)
    c2 = iv_sweep('Cramorant', 'PECK', ['DIVE', 'FLY'],
                  'great', False, opp, movesets, scen,
                  opp_iv_mode='pvpoke:pogodives', use_sweep_cache=True)
    assert c2[1] > 0, 'Cram pogodives sweep wrongly aliased to base tier'
    assert c1[2] != c2[2], (
        'pogodives tier produced identical Cramorant scores -- the tier '
        'is not live through the sweep path')
    # And both tiers now serve warm from their own columns.
    c1b = iv_sweep('Cramorant', 'PECK', ['DIVE', 'FLY'],
                   'great', False, opp, movesets, scen,
                   opp_iv_mode='pvpoke', use_sweep_cache=True)
    c2b = iv_sweep('Cramorant', 'PECK', ['DIVE', 'FLY'],
                   'great', False, opp, movesets, scen,
                   opp_iv_mode='pvpoke:pogodives', use_sweep_cache=True)
    assert c1b[1] == 0 and c2b[1] == 0
    assert c1b[2] == c1[2] and c2b[2] == c2[2]


def test_start_scenario_sheet_exemptions():
    """Start-scenario SHEET (2026-08-26 strict-bar campaign, generalizing
    the round-7 2-0 exemption): a side whose _POGODIVES_SHEET row is None
    plays plain PvPoke (the flag stays False); every other start keeps
    the strat.

    Exempt today: (2, 0) and (2, 1).

    (2, 1) has been exempt TWICE. It was exempt mid-campaign (pre-sheet it
    was strat-on and net-NEGATIVE: GL -1175 win-cells / -27.6 rating),
    then the ready-nuke gate rule was discovered and full-tensor verified,
    then the Twilight Trails rebalance took that rule back below zero
    (2026-09-10: no net wins, -1.325 mean in UL, all of it Jellicent whose
    SHADOW_BALL went 100 -> 90). Re-exempted rather than re-tuned because
    a sweep found EVERY firing setting negative.

    Start-scenario, not live-state -- the flag is set at battle start
    and does NOT flip when shields are consumed mid-fight."""
    def flags_for(s1, s2):
        c1 = _make_battle_pokemon('Cramorant', 'PECK', ['DIVE', 'HYDRO_PUMP'],
                                  'great', s1, 5, 15, 15)
        c2 = _make_battle_pokemon('Registeel', 'LOCK_ON',
                                  ['FLASH_CANNON', 'FOCUS_BLAST'],
                                  'great', s2, 15, 15, 15)
        simulate(c1, c2, charged_policy_0=pogodives_dp,
                 charged_policy_1=pvpoke_dp,
                 shield_policy_0=pogodives_shield)
        assert c1._start_shields == (s1, s2)
        return c1._pogodives

    import gopvpsim.battle as B
    exempt = {s for s, row in B._POGODIVES_SHEET.items() if row is None}
    assert exempt == {(2, 0), (2, 1)}
    for s1 in (0, 1, 2):
        for s2 in (0, 1, 2):
            expected = (s1, s2) not in exempt
            assert flags_for(s1, s2) is expected, (s1, s2)
    # The exemption is per-SIDE: a pogodives side starting 0 shields vs a
    # 2-shield opponent keeps the strat (it is BEHIND, not ahead).
    c1 = _make_battle_pokemon('Cramorant', 'PECK', ['DIVE', 'HYDRO_PUMP'],
                              'great', 0, 5, 15, 15)
    # (Opponent is not a Cramorant: the mirror has no sheet at all,
    # test_sheet_is_off_in_the_mirror. The flag itself is species-blind.)
    c2 = _make_battle_pokemon('Registeel', 'LOCK_ON',
                              ['FLASH_CANNON', 'FOCUS_BLAST'],
                              'great', 2, 15, 15, 15)
    simulate(c1, c2, charged_policy_0=pogodives_dp, charged_policy_1=pogodives_dp)
    assert c1._pogodives is True
    assert c2._pogodives is False        # the 2-0 side reverts


def test_sheet_gate_conditions():
    """Per-start-scenario gate conditions (2026-08-26 sheet). Direct unit
    probes of _cram_dive_gate_dpe: at (1,0) the gate is OFF (pre-sheet:
    3.0 fired and 1v0 ran GL -15.8 rating); at (0,0) it needs CMP won
    AND low opponent fast DPT; at (0,1) CMP alone; at (2,2) additionally
    the opponent's cheapest charged move under 55 energy."""
    import gopvpsim.battle as B

    def probe(start, cram_atk, opp_atk, opp_fast_power=6, opp_cheapest=45):
        cram = make_bp(atk=cram_atk, hp=130,
                       fast=make_fast(power=6, energy_gain=8),
                       charged=[make_charged(power=65, energy=40)])
        opp = make_bp(atk=opp_atk, hp=140,
                      fast=make_fast(power=opp_fast_power, energy_gain=8),
                      charged=[make_charged(power=90, energy=opp_cheapest)])
        cram._pogodives = True
        cram._start_shields = start
        opp.fast_move['_turns'] = 2
        return B._cram_dive_gate_dpe(cram, opp)

    PG, PV = B._POGODIVES_DIVE_GATE_DPE, B._CRAM_DIVE_GATE_DPE
    assert probe((1, 0), 120, 100) == PV          # gate off at 1v0
    assert probe((1, 1), 100, 120) == PG          # 'always' ignores cmp
    assert probe((0, 0), 120, 100) == PG          # cmp won
    assert probe((0, 0), 100, 120) == PV          # cmp lost
    # v4: 0v0's DPT term was deleted -- high opp DPT no longer reverts.
    assert probe((0, 0), 120, 100, opp_fast_power=40) == PG
    assert probe((0, 1), 120, 100, opp_fast_power=40) == PG   # 0v1: cmp only
    assert probe((2, 2), 100, 120, opp_cheapest=55) == PG     # v4: 'always'
    # The retired cmp_dpt / cmp_dpt_e modes stay available: synthetic rows.
    saved = B._POGODIVES_SHEET
    try:
        B._POGODIVES_SHEET = dict(saved)
        B._POGODIVES_SHEET[(0, 0)] = {'gate': 'cmp_dpt', 'tank_aggr': None,
                                      'tank_rule': 'lead'}
        B._POGODIVES_SHEET[(2, 2)] = {'gate': 'cmp_dpt_e', 'tank_aggr': None,
                                      'tank_rule': 'lead'}
        assert probe((0, 0), 120, 100, opp_fast_power=40) == PV   # high dpt
        assert probe((0, 0), 120, 100) == PG
        assert probe((2, 2), 120, 100, opp_cheapest=55) == PV     # nuke moves
        assert probe((2, 2), 120, 100, opp_cheapest=45) == PG
    finally:
        B._POGODIVES_SHEET = saved


def test_sheet_tank_rules():
    """Per-start-scenario tank rules (2026-08-26 sheet). Direct unit
    probes of _cram_tank_mult: (1,0) uses the lead rule at aggressive
    2.0 (pre-sheet: 1.4); (2,2) is tank-PLAIN (aggr 2.2 both branches,
    v3 -- the v1 cheap tank was vacuous and the v2 cheap_frac 0.30
    broke Dive+Surf); the 'cheap' rule mechanism itself is probed via
    a synthetic sheet row."""
    import gopvpsim.battle as B

    def mults(start, damage):
        cram = make_bp(atk=110, hp=130,
                       fast=make_fast(power=6, energy_gain=8),
                       charged=[make_charged(power=65, energy=40)])
        opp = make_bp(atk=110, hp=140,
                      fast=make_fast(power=6, energy_gain=8),
                      charged=[make_charged(power=90, energy=45)])
        cram._pogodives = True
        cram._start_shields = start
        return B._cram_tank_mult(opp, cram, damage)

    # v5: 1v0 uses the loaded-opponent rule -- without energy info the
    # fail-safe is conservative; the loaded/unloaded split is probed in
    # test_sheet_2v2_loaded_tank (same mechanism).
    assert mults((1, 0), 30) == B._POGODIVES_TANK_CONSERVATIVE
    assert mults((1, 1), 30) == B._POGODIVES_TANK_AGGRESSIVE   # default 1.4
    # v4 2v2 'lead_ready': without the energy argument the rule is
    # conservative (fail-safe); the loaded/unloaded split is probed in
    # test_sheet_2v2_loaded_tank.
    assert mults((2, 2), 20) == 2.2
    # The 'cheap' tank mechanism (kept for future rows): synthetic row.
    saved = B._POGODIVES_SHEET
    try:
        B._POGODIVES_SHEET = dict(saved)
        B._POGODIVES_SHEET[(2, 2)] = {'gate': 'always', 'tank_aggr': 1.8,
                                      'tank_rule': 'cheap',
                                      'cheap_frac': 0.30}
        cap = int(0.30 * 130)
        assert mults((2, 2), cap) == 1.8
        assert mults((2, 2), cap + 5) == B._POGODIVES_TANK_CONSERVATIVE
    finally:
        B._POGODIVES_SHEET = saved


def test_sheet_2v2_loaded_tank():
    """v4 2v2 'lead_ready' tank: decline the shield at 1.6 only while
    the opponent's POST-THROW energy still covers another charged move;
    if the throw empties their bar, take the shield (2.2)."""
    import gopvpsim.battle as B

    def mult(energy_after):
        cram = make_bp(atk=110, hp=130, fast=make_fast(power=6, energy_gain=8),
                       charged=[make_charged(power=65, energy=40)])
        opp = make_bp(atk=110, hp=140, fast=make_fast(power=6, energy_gain=8),
                      charged=[make_charged(power=90, energy=45)])
        cram._pogodives = True
        cram._start_shields = (2, 2)
        return B._cram_tank_mult(opp, cram, 30, energy_after)

    assert mult(45) == 1.6      # still loaded: tank
    assert mult(44) == 2.2      # emptied below their cheapest: shield
    assert mult(None) == 2.2    # no energy info: fail-safe conservative


def test_sheet_0v0_cmp_e_or_dive_gate():
    """v5 0v0 gate: (CMP won AND opp charged all >= 40 energy) OR
    (Dive missile-sized AND missile worth >= 4.2 fast moves). The
    second branch needs the caller's gulp damage (the DP site passes
    it); without it only the first branch can fire (fail-safe)."""
    import gopvpsim.battle as B

    def probe(cram_atk=120, opp_atk=100, opp_cost=45, gulp_dmg=None,
              opp_hp=140, cram_fast_power=6):
        cram = make_bp(atk=cram_atk, hp=130,
                       fast=make_fast(power=cram_fast_power, energy_gain=8),
                       charged=[make_charged(power=65, energy=40)])
        opp = make_bp(atk=opp_atk, hp=opp_hp,
                      fast=make_fast(power=3, energy_gain=8),
                      charged=[make_charged(power=90, energy=opp_cost)])
        cram._pogodives = True
        cram._start_shields = (0, 0)
        opp.fast_move['_turns'] = 2
        return B._cram_dive_gate_dpe(cram, opp, gulp_dmg=gulp_dmg)

    PG, PV = B._POGODIVES_DIVE_GATE_DPE, B._CRAM_DIVE_GATE_DPE
    assert probe() == PG                          # cmp + expensive
    assert probe(opp_cost=35) == PV               # cheap moves, no gulp info
    assert probe(cram_atk=90) == PV               # cmp lost, no gulp info
    # Second branch: missile-sized Dive + missile >= 4.2 * fast damage.
    # opp_hp=140 -> threshold dmg 21, missile = int(21)+1 = 22.
    big = probe(cram_atk=90, gulp_dmg=25, cram_fast_power=1)
    assert big == PG                              # low fast dmg -> ratio ok
    assert probe(cram_atk=90, gulp_dmg=15, cram_fast_power=1) == PV  # small dive
    assert probe(cram_atk=90, gulp_dmg=25, cram_fast_power=20) == PV  # big fast


def test_missile_frac_matches_gamemaster():
    """Change-propagation guard (skeptic 2026-08-26): the 0v0 gate's
    _POGODIVES_GATE_MISSILE_FRAC doubles as the Gulp Missile damage
    model, so it must track the gamemaster's percentMaxHP payload."""
    import gopvpsim.battle as B
    from gopvpsim.moves import get_moves
    _, charged = get_moves()
    missiles = [m for mid, m in charged.items() if 'GULP_MISSILE' in mid]
    assert missiles, 'no Gulp Missile moves in the gamemaster'
    for m in missiles:
        assert m.get('damageMethod') == 'percentMaxHP'
        assert m.get('power') == B._POGODIVES_GATE_MISSILE_FRAC * 100


# --- Mirror exemption: no sheet against a Cramorant -----------------------

_MIRROR_OPP = ('PECK', ['DIVE', 'FLY'], (15, 15, 15))


def _mirror(focal, s0, s1, pol0, pol1):
    a = _make_battle_pokemon('Cramorant', focal[0], focal[1], 'ultra', s0,
                             *focal[2])
    b = _make_battle_pokemon('Cramorant', _MIRROR_OPP[0], _MIRROR_OPP[1],
                             'ultra', s1, *_MIRROR_OPP[2])
    kw = {}
    if pol0 is pogodives_dp:
        kw['shield_policy_0'] = pogodives_shield
    if pol1 is pogodives_dp:
        kw['shield_policy_1'] = pogodives_shield
    r = simulate(a, b, charged_policy_0=pol0, charged_policy_1=pol1, **kw)
    return r.pvpoke_score(0), a, b


@pytest.mark.parametrize("focal, s0, s1, plain, pre_sp, pre_ss", [
    # Ultra 1v1: the focal's sheet row used to be on (580 either way).
    (('PECK', ['DIVE', 'FLY'], (15, 14, 5)), 1, 1, 481, 580, 580),
    # Ultra 2v0: the focal's start is exempt; the OPPONENT's (0, 2) row
    # used to be on when it played the strat (433).
    (('PECK', ['DIVE', 'SURF'], (3, 14, 0)), 2, 0, 641, 641, 433),
])
def test_sheet_is_off_in_the_mirror(focal, s0, s1, plain, pre_sp, pre_ss):
    """Against a Cramorant, neither side plays the sheet: the rows were
    tuned against PvPoke's AI and sheet-vs-sheet has no stable best reply.
    FAILING-FIRST: before the exemption the strat scored `pre_sp` against a
    PvPoke mirror and `pre_ss` against a strat mirror; now both equal the
    plain score (U1 does not fire in these cells)."""
    assert (pre_sp, pre_ss) != (plain, plain)
    assert _mirror(focal, s0, s1, pvpoke_dp, pvpoke_dp)[0] == plain
    for pol1 in (pvpoke_dp, pogodives_dp):
        score, a, b = _mirror(focal, s0, s1, pogodives_dp, pol1)
        assert score == plain
        assert a._pogodives is False and b._pogodives is False
        assert a._strat_universal is True     # U1 stays on in the mirror
