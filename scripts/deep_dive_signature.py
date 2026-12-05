"""Damage-signature dedup for deep-dive IV sweeps (arc S3, 2026-06-10).

Two focal IV profiles fight bit-identical battles against a given
opponent whenever every stat-derived value the battle engine consumes
is identical. The audit of battle.py / _dp_jit.py found exactly three
ways raw stats enter a battle:

  1. damage:  every damage number flows through
     ``moves.damage(power, atk * stage_mult, def_ * stage_mult, ...)``
     (per-move, per-stat-stage; see _ensure_dmg_cache /
     _ensure_dp_cache);
  2. CMP:     pairwise attack-priority comparisons between the two
     combatants (``>``, ``>=``, ``<``, ``!=`` at the CMP/ordering sites
     in battle.py), captured exactly by the 3-way sign of
     (focal.cmp_atk - opp.cmp_atk). NB this is the PRE-SHADOW attack
     (the x1.2 boosts damage but not priority), carried per form as
     ``cmp_atk`` = (base atk + atk IV) * CPM, the same expression the
     engine's ``raw_atk`` uses. Until 2026-09-23 this column divided the
     effective attack by 1.2, a round trip that comes back one ULP low for
     some spreads, so an exact CMP tie against a shadow side was signed as
     a win or loss and grouped with the wrong fight (the engine dropped the
     same round trip in ebf5944, 2026-09-20);
  3. HP:      the integer max HP.

Everything else (moves, types, energy, cooldowns, buff config, form
triggers) is identical across profiles of one sweep. So the
"signature" of a (focal profile, opponent) pair is the tuple of all
damage values both directions (over every reachable stat-stage
combination, for every form combination when either side changes
form), the CMP sign per form combination, and the HP. Profiles with
equal signatures get one representative sim; the score fans out.

Stat stages only move when something can move them. Mutation sites:
  - _apply_move_buffs (buffTarget-aware: 'self'/'opponent'/'both',
    gated on buffApplyChance > 0 — the deterministic meter fires
    eventually for any chance > 0);
  - would_shield's temporary projection (battle.py:466-473), which
    IGNORES buffTarget: any charged move with buffs[0] > 0 moves the
    thrower's atk stage; otherwise buffs[1] moves the shield
    decider's def stage;
  - form-change nativeStatBuffs (applied to the mon entering the
    form, e.g. Mimikyu Busted);
  - pvpoke_dp's plan projection (_cm_buff_delta): a chance-1
    opponent-target DEFENSE debuff on the planner's own charged move is
    modeled as +stages on the planner's ATTACK, and the DP reads damage
    at those attack stages. Added 2026-09-23: before, Sand Tomb /
    Bulldoze users' attack axis stayed at stage 0 in the signature, and
    ``atk*1.25/def`` vs ``atk/(def*0.8)`` floors differ at rare
    boundaries, so spreads that planned differently were merged.
A stage axis that nothing can move stays at 0, and the signature
only carries the stage-0 damage row. A movable axis carries the stages
it can reach (stage_ranges): every mutation site adds a signed delta and
clamps to [-4, +4], and the battle starts at the start form's
nativeStatBuffs stage (else 0), so an axis whose sources only LOWER it
never leaves [-4, start] and one whose sources only RAISE it never leaves
[start, +4] (the engine's _ensure_dp_cache already skips the unreachable
direction the same way). The projections (would_shield, the DP plan)
start from the current stage and add their own signed delta, so they are
covered by counting their delta's sign as a source. A reachable superset
is enough: over-inclusion can only reduce dedup, never correctness.
would_shield's decider-def projection reads only the attacker's fast-move
damage, so charged moves carry the narrower defense rows of
stage_ranges(charged=True).

Floating-point exactness: damage_vec and moves.damage now share ONE
spelling of the formula's constant half (``moves.damage_constant``,
``0.5 * BONUS * power * stab * eff * mega``) and both then apply
``* atk / def_`` inside the floor, so the operand order cannot drift
between them. Stage-adjusted stats are computed as
``stat * _stat_stage_mult(s)`` exactly like the engine. IEEE-754
float64 elementwise ops in numpy are bit-identical to Python scalar
float ops, so vectorized floors match math.floor per element
(pinned by tests/test_signature_dedup.py and
tests/test_damage_formula_parity.py).
"""
import numpy as np

from gopvpsim.battle import _stat_stage_mult
from gopvpsim.formchange import build_form_change_state
from gopvpsim.moves import damage_constant, mega_multiplier
from gopvpsim.pokemon import CPM, mega_level_from_tags

FULL_STAGES = tuple(range(-4, 5))
ZERO_STAGE = (0,)


def damage_vec(power, atk, def_, move_type, attacker_types, defender_types,
               mega_mult=1.0):
    """Vectorized bit-exact mirror of gopvpsim.moves.damage.

    ``atk`` / ``def_`` may be scalars or float64 arrays (at least one
    should be an array). Returns an int64 array.

    This is a DELIBERATE duplicate of the scalar ``moves.damage``: it
    evaluates the formula across whole 4096-IV arrays at once, and calling
    the scalar form per element is not viable at sweep scale. What it must
    NOT duplicate is the formula's constant half -- that comes from
    ``moves.damage_constant``, so the operand order cannot drift out from
    under it. Bit-exactness against the scalar form (mega path included) is
    pinned by tests/test_damage_formula_parity.py.
    """
    k = damage_constant(power, move_type, attacker_types, defender_types,
                        mega_mult)
    return np.floor(k * atk / def_).astype(np.int64) + 1


def _form_dict(types, fast_move, charged_moves, atk, def_, cmp_atk):
    return {
        'types': tuple(types),
        'fast': fast_move,
        'charged': list(charged_moves),
        'atk': atk,
        'def_': def_,
        'cmp_atk': cmp_atk,   # pre-shadow attack (BattlePokemon.raw_atk)
    }


def _extra_charged_moves(mon):
    """Auto-fired extra charged moves (Cramorant's Gulp Missiles) the
    battle can use even though no moveset lists them (they live in
    BattlePokemon._extra_charged, keyed off the prey form's exit move).

    Included in the form-changer's alt-form charged lists for SIGNATURE
    purposes: their opponent-debuffs make the OTHER side's stage axes
    movable (movable_axes reads them from oth_all), and the extra
    damage_vec rows they add to the key are conservative -- a
    deterministic extra key component can only SPLIT dedup groups, never
    merge them. (The missile's true flat damage is floor(15% of the
    target's max_hp)+1, and max_hp is already a key component, so no
    real dimension is missing either way.)
    """
    if mon.get('formChange') is None:
        return []
    from gopvpsim.moves import get_moves
    _, all_charged = get_moves()
    return [all_charged[mid] for mid in mon.get('extraChargedMoves') or []]


def _native_movability(cfgs):
    """(atk_movable, def_movable) from nativeStatBuffs across form configs."""
    atk_mov = def_mov = False
    for cfg in cfgs:
        if cfg is None:
            continue
        for fd in cfg.forms:
            if fd.native_stat_buffs is not None:
                if fd.native_stat_buffs[0] != 0:
                    atk_mov = True
                if fd.native_stat_buffs[1] != 0:
                    def_mov = True
    return atk_mov, def_mov


def _native_dirs(cfgs, start_buffs):
    """(atk signs, def signs) of every nativeStatBuffs entry across form
    configs, plus the battle-start stages (the start form's
    nativeStatBuffs, clamped: formchange.build_form_change_state sets
    them as initial_atk_stage / initial_def_stage even when the form has
    no formChange config of its own, e.g. Mimikyu (Busted))."""
    atk_dirs, def_dirs = set(), set()
    for cfg in cfgs:
        if cfg is None:
            continue
        for fd in cfg.forms:
            if fd.native_stat_buffs is not None:
                _add_sign(atk_dirs, fd.native_stat_buffs[0])
                _add_sign(def_dirs, fd.native_stat_buffs[1])
    init_atk = init_def = 0
    if start_buffs and any(b != 0 for b in start_buffs):
        init_atk = max(-4, min(4, start_buffs[0]))
        init_def = max(-4, min(4, start_buffs[1]))
    return {'native_atk_dirs': atk_dirs, 'native_def_dirs': def_dirs,
            'init_atk': init_atk, 'init_def': init_def}


def _add_sign(dirs, x):
    if x > 0:
        dirs.add(1)
    elif x < 0:
        dirs.add(-1)


def build_focal_side(focal_mon, focal_types, fm_template, cms_template,
                     profile_list, league_cp, shadow):
    """Build the focal-side signature struct from sweep profile tuples.

    profile_list entries: (pk, atk, def_, hp, atk_iv, def_iv, sta_iv, level)
    — the same tuples iv_sweep hands to the workers.
    """
    atk = np.array([p[1] for p in profile_list], dtype=np.float64)
    def_ = np.array([p[2] for p in profile_list], dtype=np.float64)
    hp = np.array([p[3] for p in profile_list], dtype=np.int64)
    # Same expression as pokemon.Pokemon.raw_atk / sweep._build_side.
    base_atk = focal_mon['baseStats']['atk']
    cmp_atk = np.array([(base_atk + p[4]) * CPM[p[7]] for p in profile_list],
                       dtype=np.float64)
    forms = [_form_dict(focal_types, fm_template, cms_template, atk, def_,
                        cmp_atk)]
    cfg0 = None
    if focal_mon.get('formChange') is not None:
        extras = _extra_charged_moves(focal_mon)
        alt_atks, alt_defs, alt_raws = {}, {}, {}   # form idx -> per-profile
        base_atks, base_defs, base_raws = [], [], []
        for p in profile_list:
            cfg = build_form_change_state(
                focal_mon, p[4], p[5], p[6], p[7], league_cp, shadow,
                fm_template, cms_template)
            if cfg is None:
                break
            cfg0 = cfg
            # EVERY alt form (Cramorant has two: Gulping and Gorging).
            for fi in range(1, len(cfg.forms)):
                alt_atks.setdefault(fi, []).append(cfg.forms[fi].atk)
                alt_defs.setdefault(fi, []).append(cfg.forms[fi].def_)
                alt_raws.setdefault(fi, []).append(cfg.forms[fi].raw_atk)
            base_atks.append(cfg.forms[0].atk)
            base_defs.append(cfg.forms[0].def_)
            base_raws.append(cfg.forms[0].raw_atk)
        if cfg0 is not None:
            for fi in range(1, len(cfg0.forms)):
                f = cfg0.forms[fi]
                forms.append(_form_dict(
                    f.types, f.fast_move, list(f.charged_moves) + extras,
                    np.array(alt_atks[fi], dtype=np.float64),
                    np.array(alt_defs[fi], dtype=np.float64),
                    np.array(alt_raws[fi], dtype=np.float64)))
            # apply_form_change restores the base form from FormData's
            # recomputed stats; if those ever drift bitwise from the
            # construction-time stats, treat the recomputation as a
            # third "form" so the signature still covers every value
            # the battle can use. (Same expression today — this is
            # belt-and-braces, normally dead.)
            b_atk = np.array(base_atks, dtype=np.float64)
            b_def = np.array(base_defs, dtype=np.float64)
            b_raw = np.array(base_raws, dtype=np.float64)
            if not (np.array_equal(b_atk, atk) and np.array_equal(b_def, def_)
                    and np.array_equal(b_raw, cmp_atk)):
                forms.append(_form_dict(
                    cfg0.forms[0].types, cfg0.forms[0].fast_move,
                    cfg0.forms[0].charged_moves, b_atk, b_def, b_raw))
    native_atk, native_def = _native_movability([cfg0])
    # Mega Level is a property of the SPECIES, not the form: no mega has a
    # formChange today, so one value per side is exact. (If one ever gains
    # one, apply_form_change re-resolves the level per form and this would
    # become conservative -- an over-broad key can only split dedup groups,
    # never merge them, so it stays sound.)
    return {'forms': forms, 'hp': hp, 'shadow': bool(shadow),
            'mega_level': mega_level_from_tags(focal_mon.get('tags')),
            'native_atk': native_atk, 'native_def': native_def,
            **_native_dirs([cfg0], focal_mon.get('nativeStatBuffs'))}


def build_opp_side(opp, league_cp):
    """Build the opponent-side signature struct from an iv_sweep
    opp_cache entry (scalar stats)."""
    # Same expression as sweep._build_side's raw_atk for the opponent.
    raw = float((opp['mon']['baseStats']['atk'] + opp['ivs'][0])
                * CPM[opp['level']])
    forms = [_form_dict(opp['types'], opp['fm'], opp['cms'],
                        float(opp['atk']), float(opp['def_']), raw)]
    cfg = None
    if opp['mon'].get('formChange') is not None:
        cfg = build_form_change_state(
            opp['mon'], *opp['ivs'], opp['level'], league_cp,
            opp['shadow'], opp['fm'], opp['cms'])
        if cfg is not None:
            extras = _extra_charged_moves(opp['mon'])
            for fi in range(1, len(cfg.forms)):
                f = cfg.forms[fi]
                forms.append(_form_dict(f.types, f.fast_move,
                                        list(f.charged_moves) + extras,
                                        f.atk, f.def_, f.raw_atk))
            f0 = cfg.forms[0]
            if (f0.atk != opp['atk'] or f0.def_ != opp['def_']
                    or f0.raw_atk != raw):
                forms.append(_form_dict(f0.types, f0.fast_move,
                                        f0.charged_moves, f0.atk, f0.def_,
                                        f0.raw_atk))
    native_atk, native_def = _native_movability([cfg])
    return {'forms': forms, 'shadow': bool(opp['shadow']),
            'mega_level': mega_level_from_tags(opp['mon'].get('tags')),
            'native_atk': native_atk, 'native_def': native_def,
            **_native_dirs([cfg], opp['mon'].get('nativeStatBuffs'))}


def _side_moves(side):
    """(all moves, charged-only moves) across a side's forms."""
    all_moves, charged = [], []
    for f in side['forms']:
        all_moves.append(f['fast'])
        all_moves.extend(f['charged'])
        charged.extend(f['charged'])
    return all_moves, charged


def _chance(m):
    raw = m.get('buffApplyChance', 0)
    return float(raw) if raw else 0.0


def movable_axes(side, other):
    """Return (atk_movable, def_movable) for `side`, given both sides'
    movesets — the exact superset of the engine's stage-mutation sites
    (see module docstring)."""
    own_all, own_charged = _side_moves(side)
    oth_all, oth_charged = _side_moves(other)

    def b(m):
        return m.get('buffs') or (0, 0)

    atk_mov = side['native_atk'] or any(
        # _apply_move_buffs: own self/both-target moves touching atk
        b(m)[0] != 0 and _chance(m) > 0
        and m.get('buffTarget', 'opponent') in ('self', 'both')
        for m in own_all if m.get('buffs')
    ) or any(
        # would_shield temp projection: own charged move with atk buff
        b(m)[0] > 0 for m in own_charged if m.get('buffs')
    ) or any(
        # _apply_move_buffs: other side's opponent/both-target moves
        b(m)[0] != 0 and _chance(m) > 0
        and m.get('buffTarget', 'opponent') in ('opponent', 'both')
        for m in oth_all if m.get('buffs')
    ) or any(
        # pvpoke_dp plan projection (_cm_buff_delta): own chance-1
        # opponent-target def debuff -> +stages on OUR attack in the DP
        b(m)[1] != 0 and _chance(m) == 1
        and m.get('buffTarget') == 'opponent'
        for m in own_charged if m.get('buffs')
    )

    def_mov = side['native_def'] or any(
        b(m)[1] != 0 and _chance(m) > 0
        and m.get('buffTarget', 'opponent') in ('self', 'both')
        for m in own_all if m.get('buffs')
    ) or any(
        b(m)[1] != 0 and _chance(m) > 0
        and m.get('buffTarget', 'opponent') in ('opponent', 'both')
        for m in oth_all if m.get('buffs')
    ) or any(
        # would_shield else-branch: other side's charged move without a
        # positive atk buff applies buffs[1] to OUR def stage
        b(m)[0] <= 0 and b(m)[1] != 0 for m in oth_charged if m.get('buffs')
    )
    return atk_mov, def_mov


def stage_ranges(side, other, charged=False):
    """Return ((atk_lo, atk_hi), (def_lo, def_hi)): the stages `side`'s
    axes can take, given both sides' movesets. The same mutation sites as
    movable_axes, each counted with the SIGN of its delta:

      - _apply_move_buffs: own self/both-target moves (buffsSelf for
        'both') and the other side's opponent/both-target moves
        (buffsOpponent for 'both'), chance > 0; for 'both' the generic
        'buffs' signs are counted too (a superset);
      - would_shield's projection, which reads the generic 'buffs' and
        ignores buffTarget and chance: an own charged move with
        buffs[0] > 0 raises our atk; an other-side charged move with
        buffs[0] <= 0 moves our def by buffs[1];
      - the DP plan projection (_cm_buff_delta): own chance-1 charged
        moves, self-target buffs[0], opponent-target -buffs[1];
      - nativeStatBuffs of every form, and the battle-start stage.

    lo is -4 if any source is negative, hi is +4 if any is positive, and
    the range always holds 0 and the start stage.

    charged=True gives the def range at which the other side's CHARGED-move
    damage is ever read: would_shield's projection reads only the
    attacker's FAST damage at the projected stage (its charged-move threat
    loop runs after the reset, and the damage of the move itself is taken
    before the projection), so its decider-def clause is left out. Its
    thrower-atk clause stays: every charged move with buffs[0] > 0 in
    today's gamemaster is a chance > 0 self/both move, already a real
    source, so leaving it out would split nothing.
    """
    own_all, own_charged = _side_moves(side)
    oth_all, oth_charged = _side_moves(other)
    # A side built without the signed native fields (by hand) falls back
    # to its native_* flags, counted in both directions.
    atk_dirs = set(side.get('native_atk_dirs',
                            (-1, 1) if side['native_atk'] else ()))
    def_dirs = set(side.get('native_def_dirs',
                            (-1, 1) if side['native_def'] else ()))

    for m in own_all:
        buffs = m.get('buffs')
        if not buffs or _chance(m) <= 0:
            continue
        t = m.get('buffTarget', 'opponent')
        if t in ('self', 'both'):
            arrs = [buffs] + ([m['buffsSelf']] if t == 'both'
                              and m.get('buffsSelf') else [])
            for sb in arrs:
                _add_sign(atk_dirs, sb[0])
                _add_sign(def_dirs, sb[1])
    for m in oth_all:
        buffs = m.get('buffs')
        if not buffs or _chance(m) <= 0:
            continue
        t = m.get('buffTarget', 'opponent')
        if t in ('opponent', 'both'):
            arrs = [buffs] + ([m['buffsOpponent']] if t == 'both'
                              and m.get('buffsOpponent') else [])
            for ob in arrs:
                _add_sign(atk_dirs, ob[0])
                _add_sign(def_dirs, ob[1])
    for m in own_charged:
        buffs = m.get('buffs')
        if not buffs:
            continue
        if buffs[0] > 0:                      # would_shield, thrower atk
            atk_dirs.add(1)
        if _chance(m) == 1:                   # _cm_buff_delta
            t = m.get('buffTarget', '')
            if t == 'self':
                _add_sign(atk_dirs, buffs[0])
            elif t == 'opponent':
                _add_sign(atk_dirs, -buffs[1])
    for m in oth_charged:
        buffs = m.get('buffs')
        if buffs and buffs[0] <= 0 and not charged:  # would_shield, decider def
            _add_sign(def_dirs, buffs[1])

    def span(dirs, init):
        lo = -4 if -1 in dirs else 0
        hi = 4 if 1 in dirs else 0
        return min(lo, init), max(hi, init)

    return (span(atk_dirs, side.get('init_atk', 0)),
            span(def_dirs, side.get('init_def', 0)))


def signature_groups(focal_side, opp_side):
    """Group focal profiles by battle signature vs one opponent.

    Returns a list of (rep_pos, member_positions) — positions index
    into the profile_list that built focal_side. Profiles in one group
    fight bit-identical battles vs this opponent in every shield
    scenario, so one representative sim covers the group.
    """
    return _signature_groups(focal_side, opp_side, True)


def _signature_groups(focal_side, opp_side, directional):
    """signature_groups; directional=False is the older grouping (a
    movable axis carries all of -4..+4, per movable_axes, and no
    effective-attack column), which migrate_cache uses to rebuild
    historical groupings."""
    n = len(focal_side['hp'])
    if directional:
        (fa, fd) = stage_ranges(focal_side, opp_side)
        (oa, od) = stage_ranges(opp_side, focal_side)
        a_f = tuple(range(fa[0], fa[1] + 1))
        d_f = tuple(range(fd[0], fd[1] + 1))
        a_o = tuple(range(oa[0], oa[1] + 1))
        d_o = tuple(range(od[0], od[1] + 1))
        # Charged moves are read only at the defense rows of
        # stage_ranges(charged=True); fast moves keep the full ranges.
        fdc = stage_ranges(focal_side, opp_side, charged=True)[1]
        odc = stage_ranges(opp_side, focal_side, charged=True)[1]
        d_fc = tuple(range(fdc[0], fdc[1] + 1))
        d_oc = tuple(range(odc[0], odc[1] + 1))
    else:
        f_atk_mov, f_def_mov = movable_axes(focal_side, opp_side)
        o_atk_mov, o_def_mov = movable_axes(opp_side, focal_side)
        a_f = FULL_STAGES if f_atk_mov else ZERO_STAGE
        d_f = FULL_STAGES if f_def_mov else ZERO_STAGE
        a_o = FULL_STAGES if o_atk_mov else ZERO_STAGE
        d_o = FULL_STAGES if o_def_mov else ZERO_STAGE
        d_fc, d_oc = d_f, d_o

    cols = [focal_side['hp']]
    for ff in focal_side['forms']:
        for of in opp_side['forms']:
            # CMP: 3-way sign covers >, >=, <, != comparisons, on the
            # carried pre-shadow attack (never atk / 1.2 -- see docstring)
            cols.append(np.sign(
                ff['cmp_atk'] - of['cmp_atk']).astype(np.int64))
            if directional:
                # Cramorant's pogodives early-Dive rule compares EFFECTIVE
                # attacks (battle._cram_dive_gate_dpe: attacker.atk vs
                # defender.atk), which differs from the CMP sign when one
                # side is shadow. The full-range stage rows happened to
                # split such profiles; the narrower directional rows do
                # not, so the sign is carried explicitly (it equals the
                # CMP column, and splits nothing, when neither side is
                # shadow).
                cols.append(np.sign(ff['atk'] - of['atk']).astype(np.int64))
            for k, m in enumerate([ff['fast'], *ff['charged']]):
                f_mega = mega_multiplier(m, focal_side['mega_level'])
                for a_s in a_f:
                    atk_eff = ff['atk'] * _stat_stage_mult(a_s)
                    for d_s in (d_oc if k else d_o):
                        def_eff = of['def_'] * _stat_stage_mult(d_s)
                        cols.append(damage_vec(
                            m['power'], atk_eff, def_eff, m['type'],
                            ff['types'], of['types'], f_mega))
            for k, m in enumerate([of['fast'], *of['charged']]):
                o_mega = mega_multiplier(m, opp_side['mega_level'])
                for a_s in a_o:
                    atk_eff = of['atk'] * _stat_stage_mult(a_s)
                    for d_s in (d_fc if k else d_f):
                        def_eff = ff['def_'] * _stat_stage_mult(d_s)
                        cols.append(damage_vec(
                            m['power'], atk_eff, def_eff, m['type'],
                            of['types'], ff['types'], o_mega))

    mat = np.column_stack(cols)
    groups = {}
    for pos in range(n):
        groups.setdefault(mat[pos].tobytes(), []).append(pos)
    return [(members[0], members) for members in groups.values()]
