"""
Numba JIT'd near-KO DP loop for pvpoke_dp.

This module isolates the hot inner DP loop from `pvpoke_dp` (battle.py) so
that numba can compile it ahead of time and cache the result on disk
(`@njit(cache=True)`).

The JIT function `_near_ko_dp_jit` is a faithful port of the pure-Python
near-KO loop: it pops the front of a queue, adds a farm-down state, then
expands the state by every charged move (ready -> insert AFTER same-turn with
dedup; not-ready -> insert BEFORE same-turn). The plan summary tracked per
state is a small set of scalars (first thrown move, max-damage move, has-
debuffing flag, net debuff count) — see `_DPState` in battle.py for the
rationale.

Each state also carries an `atk_stage` (attacker atk-stage). Chance-1
self-atk-buffs and chance-1 opp-def-debuffs increment it on throw; the
kernel indexes a precomputed per-stage damage table (9 rows, one per stage
in [-4..+4]) for `cm_dmgs` and `fast_dmg_stage`. This mirrors PvPoke's
`attackMult` accumulation in ActionLogic.js.

Numba is treated as an optional dependency. If the import fails or numba
itself errors out at compile time, this module exposes
`_near_ko_dp_jit = None` and `pvpoke_dp` falls back to the pure-Python loop
that already lives in battle.py.

Performance contract:
- Inputs are passed as numpy arrays (int64 / float64 / int8) to avoid the
  per-call object overhead Python uses.
- The queue is preallocated as parallel numpy arrays of fixed capacity
  (QUEUE_CAP). The Python version's queue rarely exceeds ~50 entries at
  steady state; capacity 1024 is comfortable headroom.
- Pop from front advances a head index (O(1)); only inserts and the
  dedup removal shift elements, and only the tail past their position.
  The live span is moved back to index 0 when an iteration's inserts
  could run past the end of the arrays.
"""
from __future__ import annotations

import numpy as np

QUEUE_CAP = 1024
MAX_ITERS = 500
TTL_STACK_CAP = 64

try:
    from numba import njit
    from numba.core import types as _nbt
except ImportError:                     # pragma: no cover - numba optional
    njit = None
    _nbt = None


def _make_jit():
    """Build the JIT function. Returns None if numba is unavailable.

    Wrapped in a builder function so an import-time numba failure (e.g.
    LLVM mismatch) degrades gracefully — battle.py's pure-Python loop
    handles the fallback.
    """
    if njit is None:
        return None

    # Explicit signature: compiles eagerly at import (served from the
    # on-disk cache after the first build) and skips lazy type inference
    # on first call in every worker process.
    _i8, _f8, _b1 = _nbt.int64, _nbt.float64, _nbt.boolean
    _sig = _nbt.Tuple((_b1, _i8, _i8, _i8, _i8, _i8, _f8, _i8, _i8))(
        _i8[:, :],         # cm_meta
        _f8[:, :],         # cm_dmgs_stage
        _i8[:],            # fast_dmg_stage
        _i8,               # root_atk_stage
        _i8,               # n_cms
        _i8,               # start_energy
        _f8,               # start_hp
        _i8,               # start_shields
        _i8,               # fast_energy
        _i8,               # fast_turns
    )

    @njit(_sig, cache=True)
    def _near_ko_dp_jit(
        cm_meta,            # int64[:,:] shape (5, n_cms), one row each:
                            #   0 energy, 1 self_debuf (0/1),
                            #   2 debuf_delta (-1/0/+1), 3 buff_delta
                            #   (atk-stage delta per throw), 4 stack_ok
                            #   (0/1: eligible for the stack-two expansion).
                            # Packed so one call unboxes one array, not five.
        cm_dmgs_stage,      # float64[:,:] shape (9, n_cms); indexed by stage+4
        fast_dmg_stage,     # int64[:]    shape (9,); indexed by stage+4
        root_atk_stage,     # int
        n_cms,              # int
        start_energy,       # int
        start_hp,           # float
        start_shields,      # int
        fast_energy,        # int
        fast_turns,         # int
    ):
        """Run the near-KO DP. Returns a 9-tuple of scalars:

            (found, first_idx, max_dmg_idx, has_debuf, debuf_count,
             final_turn, final_hp, final_shields, iters)

        ``found=False`` means no KO plan was discovered within MAX_ITERS;
        callers fall back to the best-DPE greedy. ``first_idx=-1`` means the
        plan is the trivial farm-down (no charged moves); the caller should
        return None (PvPoke "no action") in that case.
        """
        # Root-stage damage row (used for max-dmg ordering) and the
        # per-move rows, taken here so the caller passes no views.
        cm_dmgs        = cm_dmgs_stage[root_atk_stage + 4]
        cm_energy      = cm_meta[0]
        cm_self_debuf  = cm_meta[1]
        cm_debuf_delta = cm_meta[2]
        cm_buff_delta  = cm_meta[3]
        cm_stack_ok    = cm_meta[4]
        # Preallocated queue (struct of arrays).
        q_energy   = np.empty(QUEUE_CAP, dtype=np.int64)
        q_hp       = np.empty(QUEUE_CAP, dtype=np.float64)
        q_turn     = np.empty(QUEUE_CAP, dtype=np.int64)
        q_shields  = np.empty(QUEUE_CAP, dtype=np.int64)
        q_first    = np.empty(QUEUE_CAP, dtype=np.int64)
        q_max_idx  = np.empty(QUEUE_CAP, dtype=np.int64)
        q_has_deb  = np.empty(QUEUE_CAP, dtype=np.int8)
        q_deb_cnt  = np.empty(QUEUE_CAP, dtype=np.int64)
        q_atk_stg  = np.empty(QUEUE_CAP, dtype=np.int64)

        q_energy[0]  = start_energy
        q_hp[0]      = start_hp
        q_turn[0]    = 0
        q_shields[0] = start_shields
        q_first[0]   = -1
        q_max_idx[0] = -1
        q_has_deb[0] = 0
        q_deb_cnt[0] = 0
        q_atk_stg[0] = root_atk_stage
        q_size = 1
        h = 0          # head: the live queue is [h, h + q_size)

        found = False
        # Set when a non-dominated state is DROPPED because the
        # preallocated queue is full. The kernel then returns
        # iters = -1 as an overflow sentinel (signature-stable) and
        # the caller re-runs the unbounded Python loop — mirroring
        # the TTL kernel's ok=False fallback (review finding E9).
        overflowed = False
        out_first = -1
        out_max_idx = -1
        out_has_deb = np.int8(0)
        out_deb_cnt = 0
        out_turn = 0
        out_hp = 0.0
        out_shields = 0

        iters = 0
        while q_size > 0 and iters < MAX_ITERS:
            iters += 1

            # ---- Pop from front: advance the head (O(1)) ----
            curr_e       = q_energy[h]
            curr_hp      = q_hp[h]
            curr_t       = q_turn[h]
            curr_sh      = q_shields[h]
            curr_first   = q_first[h]
            curr_max_idx = q_max_idx[h]
            curr_has_deb = q_has_deb[h]
            curr_deb_cnt = q_deb_cnt[h]
            curr_atk_stg = q_atk_stg[h]
            h += 1
            q_size -= 1
            # This iteration inserts at most 1 + 2 * n_cms states. If they
            # could run past the end of the arrays, move the live span
            # back to index 0 first, so the `q_size >= QUEUE_CAP` overflow
            # checks below keep their meaning (same order, same drops).
            if h + q_size + 1 + 2 * n_cms > QUEUE_CAP:
                for k in range(q_size):
                    q_energy[k]  = q_energy[h + k]
                    q_hp[k]      = q_hp[h + k]
                    q_turn[k]    = q_turn[h + k]
                    q_shields[k] = q_shields[h + k]
                    q_first[k]   = q_first[h + k]
                    q_max_idx[k] = q_max_idx[h + k]
                    q_has_deb[k] = q_has_deb[h + k]
                    q_deb_cnt[k] = q_deb_cnt[h + k]
                    q_atk_stg[k] = q_atk_stg[h + k]
                h = 0

            # KO achieved → first plan reached is fastest (BFS-by-turn).
            if curr_hp <= 0.0:
                found = True
                out_first = curr_first
                out_max_idx = curr_max_idx
                out_has_deb = curr_has_deb
                out_deb_cnt = curr_deb_cnt
                out_turn = curr_t
                out_hp = curr_hp
                out_shields = curr_sh
                break

            curr_max_dmg = -1.0
            if curr_max_idx >= 0:
                curr_max_dmg = cm_dmgs[curr_max_idx]

            stage_row_idx = curr_atk_stg + 4
            curr_fast_dmg = fast_dmg_stage[stage_row_idx]

            # ---- Farm-down state (no new charged move thrown) ----
            # Inserted BEFORE the charged-move expansions, as in PvPoke
            # (ActionLogic.js inserts it inside the per-move loop, ahead
            # of each move's expansion; once here is equivalent -- the
            # per-move copies are identical and any farm-down pop ends
            # the search). Only a same-turn tie with a ready move (a
            # 1-turn fast move whose single hit KOs) sees the order.
            if curr_fast_dmg > 0 and curr_hp > 0.0:
                fm_to_ko = int((curr_hp + curr_fast_dmg - 1) // curr_fast_dmg)
                fd_turn = curr_t + fm_to_ko * fast_turns
                fd_energy = curr_e + fast_energy * fm_to_ko

                # Insert AFTER same-turn (<=). (PvPoke's blocking check
                # here is dead code in the JS -- no pruning.)
                i = h
                while i < h + q_size and q_turn[i] <= fd_turn:
                    i += 1

                if q_size >= QUEUE_CAP:
                    overflowed = True
                else:
                    for k in range(h + q_size, i, -1):
                        q_energy[k]  = q_energy[k - 1]
                        q_hp[k]      = q_hp[k - 1]
                        q_turn[k]    = q_turn[k - 1]
                        q_shields[k] = q_shields[k - 1]
                        q_first[k]   = q_first[k - 1]
                        q_max_idx[k] = q_max_idx[k - 1]
                        q_has_deb[k] = q_has_deb[k - 1]
                        q_deb_cnt[k] = q_deb_cnt[k - 1]
                        q_atk_stg[k] = q_atk_stg[k - 1]
                    q_energy[i]  = fd_energy
                    q_hp[i]      = 0.0
                    q_turn[i]    = fd_turn
                    q_shields[i] = curr_sh
                    q_first[i]   = curr_first
                    q_max_idx[i] = curr_max_idx
                    q_has_deb[i] = curr_has_deb
                    q_deb_cnt[i] = curr_deb_cnt
                    q_atk_stg[i] = curr_atk_stg
                    q_size += 1

            for n in range(n_cms):
                move_dmg_root = cm_dmgs[n]         # for max-dmg ordering
                move_dmg      = cm_dmgs_stage[stage_row_idx, n]
                move_e        = cm_energy[n]

                # Update scalar plan summary for the new state.
                new_first = curr_first if curr_first >= 0 else n
                if move_dmg_root > curr_max_dmg:
                    new_max_idx = n
                else:
                    new_max_idx = curr_max_idx
                new_has_deb = curr_has_deb | cm_self_debuf[n]
                new_deb_cnt = curr_deb_cnt + cm_debuf_delta[n]
                new_atk_stg = curr_atk_stg + cm_buff_delta[n]
                if new_atk_stg > 4:
                    new_atk_stg = 4
                elif new_atk_stg < -4:
                    new_atk_stg = -4

                if curr_e >= move_e:
                    # ---- Move ready: insert AFTER same-turn (<=) ----
                    new_e = curr_e - move_e
                    new_t = curr_t + 1
                    new_sh = curr_sh
                    if curr_sh > 0:
                        new_hp = curr_hp - 1.0
                        new_sh -= 1
                    else:
                        new_hp = curr_hp - move_dmg

                    # Phase 1 dedup (PvPoke ActionLogic.js 544-586): scan
                    # states at exactly turn == new_t. Same-hp same-energy
                    # same-atk_stage → keep the lower-debuff one;
                    # same-hp+atk_stage different-energy → drop the new state.
                    insert_element = True
                    i = h
                    qsz = q_size
                    while i < h + qsz and q_turn[i] == new_t:
                        if q_hp[i] == new_hp and q_atk_stg[i] == new_atk_stg:
                            if q_energy[i] == new_e:
                                if q_deb_cnt[i] > new_deb_cnt:
                                    # Pop existing worse state at i.
                                    for k in range(i, h + qsz - 1):
                                        q_energy[k]  = q_energy[k + 1]
                                        q_hp[k]      = q_hp[k + 1]
                                        q_turn[k]    = q_turn[k + 1]
                                        q_shields[k] = q_shields[k + 1]
                                        q_first[k]   = q_first[k + 1]
                                        q_max_idx[k] = q_max_idx[k + 1]
                                        q_has_deb[k] = q_has_deb[k + 1]
                                        q_deb_cnt[k] = q_deb_cnt[k + 1]
                                        q_atk_stg[k] = q_atk_stg[k + 1]
                                    qsz -= 1
                                    # do NOT advance i — new element shifted into i
                                else:
                                    insert_element = False
                                    i += 1
                            else:
                                insert_element = False
                                i += 1
                        else:
                            i += 1
                    q_size = qsz

                    if insert_element:
                        # (PvPoke's Phase-2 dominance check here is dead
                        # code in the JS — see _dp_insert_ready — so no
                        # pruning: just find the <= insertion point.)
                        i = h
                        while i < h + q_size and q_turn[i] <= new_t:
                            i += 1

                        if q_size >= QUEUE_CAP:
                            overflowed = True
                        else:
                            # Insert at position i (shift right).
                            for k in range(h + q_size, i, -1):
                                q_energy[k]  = q_energy[k - 1]
                                q_hp[k]      = q_hp[k - 1]
                                q_turn[k]    = q_turn[k - 1]
                                q_shields[k] = q_shields[k - 1]
                                q_first[k]   = q_first[k - 1]
                                q_max_idx[k] = q_max_idx[k - 1]
                                q_has_deb[k] = q_has_deb[k - 1]
                                q_deb_cnt[k] = q_deb_cnt[k - 1]
                                q_atk_stg[k] = q_atk_stg[k - 1]
                            q_energy[i]  = new_e
                            q_hp[i]      = new_hp
                            q_turn[i]    = new_t
                            q_shields[i] = new_sh
                            q_first[i]   = new_first
                            q_max_idx[i] = new_max_idx
                            q_has_deb[i] = new_has_deb
                            q_deb_cnt[i] = new_deb_cnt
                            q_atk_stg[i] = new_atk_stg
                            q_size += 1

                    # ---- Stack-two expansion, READY twin (ActionLogic.js:668-717) ----
                    # Mirrors the Python loop in battle.py: farm to
                    # 2*energy first, then throw one copy; insert AFTER
                    # same-turn (<=). fm_stack may be negative (energy
                    # already above 2*energy) -- kept verbatim.
                    if cm_stack_ok[n] != 0:
                        diff2 = 2 * move_e - curr_e
                        # ceil(diff2 / fast_energy) for any sign of diff2
                        fm_stack = -((-diff2) // fast_energy)
                        if fm_stack != 0:
                            st_e  = fm_stack * fast_energy + curr_e - move_e
                            st_hp = curr_hp - curr_fast_dmg * fm_stack
                            if curr_sh > 0:
                                st_hp -= 1.0
                            else:
                                st_hp -= move_dmg
                            st_t = curr_t + fm_stack * fast_turns + 1

                            i = h
                            while i < h + q_size and q_turn[i] <= st_t:
                                i += 1

                            if q_size >= QUEUE_CAP:
                                overflowed = True
                            else:
                                for k in range(h + q_size, i, -1):
                                    q_energy[k]  = q_energy[k - 1]
                                    q_hp[k]      = q_hp[k - 1]
                                    q_turn[k]    = q_turn[k - 1]
                                    q_shields[k] = q_shields[k - 1]
                                    q_first[k]   = q_first[k - 1]
                                    q_max_idx[k] = q_max_idx[k - 1]
                                    q_has_deb[k] = q_has_deb[k - 1]
                                    q_deb_cnt[k] = q_deb_cnt[k - 1]
                                    q_atk_stg[k] = q_atk_stg[k - 1]
                                q_energy[i]  = st_e
                                q_hp[i]      = st_hp
                                q_turn[i]    = st_t
                                q_shields[i] = new_sh
                                q_first[i]   = new_first
                                q_max_idx[i] = new_max_idx
                                q_has_deb[i] = new_has_deb
                                q_deb_cnt[i] = new_deb_cnt
                                q_atk_stg[i] = new_atk_stg
                                q_size += 1
                else:
                    # ---- Move not ready: insert BEFORE same-turn (<) ----
                    # ceil((move_e - curr_e) / fast_energy)
                    diff = move_e - curr_e
                    fm_needed = (diff + fast_energy - 1) // fast_energy
                    turns_needed = fm_needed * fast_turns
                    new_e = fm_needed * fast_energy + curr_e - move_e
                    new_t = curr_t + turns_needed + 1
                    new_sh = curr_sh
                    if curr_sh > 0:
                        new_hp = curr_hp - curr_fast_dmg * fm_needed - 1.0
                        new_sh -= 1
                    else:
                        new_hp = curr_hp - curr_fast_dmg * fm_needed - move_dmg

                    # (Dominance check dead in PvPoke — no pruning.)
                    i = h
                    while i < h + q_size and q_turn[i] < new_t:
                        i += 1

                    if q_size >= QUEUE_CAP:
                        overflowed = True
                    else:
                        for k in range(h + q_size, i, -1):
                            q_energy[k]  = q_energy[k - 1]
                            q_hp[k]      = q_hp[k - 1]
                            q_turn[k]    = q_turn[k - 1]
                            q_shields[k] = q_shields[k - 1]
                            q_first[k]   = q_first[k - 1]
                            q_max_idx[k] = q_max_idx[k - 1]
                            q_has_deb[k] = q_has_deb[k - 1]
                            q_deb_cnt[k] = q_deb_cnt[k - 1]
                            q_atk_stg[k] = q_atk_stg[k - 1]
                        q_energy[i]  = new_e
                        q_hp[i]      = new_hp
                        q_turn[i]    = new_t
                        q_shields[i] = new_sh
                        q_first[i]   = new_first
                        q_max_idx[i] = new_max_idx
                        q_has_deb[i] = new_has_deb
                        q_deb_cnt[i] = new_deb_cnt
                        q_atk_stg[i] = new_atk_stg
                        q_size += 1

                    # ---- Stack-two expansion, NOT-READY twin (ActionLogic.js:764-808) ----
                    # Same state as the ready twin, inserted BEFORE
                    # same-turn (<); fm_stack > 0 always here.
                    if cm_stack_ok[n] != 0:
                        diff2 = 2 * move_e - curr_e
                        fm_stack = -((-diff2) // fast_energy)
                        st_e  = fm_stack * fast_energy + curr_e - move_e
                        st_hp = curr_hp - curr_fast_dmg * fm_stack
                        if curr_sh > 0:
                            st_hp -= 1.0
                        else:
                            st_hp -= move_dmg
                        st_t = curr_t + fm_stack * fast_turns + 1

                        i = h
                        while i < h + q_size and q_turn[i] < st_t:
                            i += 1

                        if q_size >= QUEUE_CAP:
                            overflowed = True
                        else:
                            for k in range(h + q_size, i, -1):
                                q_energy[k]  = q_energy[k - 1]
                                q_hp[k]      = q_hp[k - 1]
                                q_turn[k]    = q_turn[k - 1]
                                q_shields[k] = q_shields[k - 1]
                                q_first[k]   = q_first[k - 1]
                                q_max_idx[k] = q_max_idx[k - 1]
                                q_has_deb[k] = q_has_deb[k - 1]
                                q_deb_cnt[k] = q_deb_cnt[k - 1]
                                q_atk_stg[k] = q_atk_stg[k - 1]
                            q_energy[i]  = st_e
                            q_hp[i]      = st_hp
                            q_turn[i]    = st_t
                            q_shields[i] = new_sh
                            q_first[i]   = new_first
                            q_max_idx[i] = new_max_idx
                            q_has_deb[i] = new_has_deb
                            q_deb_cnt[i] = new_deb_cnt
                            q_atk_stg[i] = new_atk_stg
                            q_size += 1

        if overflowed:
            iters = -1
        return (found, out_first, out_max_idx, int(out_has_deb), out_deb_cnt,
                out_turn, out_hp, out_shields, iters)

    return _near_ko_dp_jit


def _make_ttl_jit():
    """Build the JIT'd turnsToLive kernel. Returns None if numba is
    unavailable.

    Faithful port of the pure-Python stack loop in
    `battle._calc_turns_to_live` (itself a port of PvPoke's
    ActionLogic.js lines 38-138). The defender-side charged-move damage
    and energy arrays are prebuilt int64 buffers cached on BattlePokemon
    (`_cached_charged_dmgs_np` / `_cm_energy_np`, rebuilt alongside the
    damage cache) — this is what makes the JIT a win; the 2026-04-07
    "round 3 false start" showed per-call np.asarray conversions eat
    the entire savings.

    Returns (ok, ttl). ok=False means the preallocated stack overflowed
    (rare: the far-future prune keeps the stack shallow) and the caller
    must fall back to the pure-Python loop. ttl is float64 (np.inf when
    no KO is found).
    """
    if njit is None:
        return None

    _i8, _f8, _b1 = _nbt.int64, _nbt.float64, _nbt.boolean
    _sig = _nbt.Tuple((_b1, _f8))(
        _i8,               # start_hp
        _i8,               # start_op_e
        _i8,               # start_turn
        _i8,               # start_shields
        _i8,               # opp_fast_damage
        _i8,               # opp_fast_energy
        _i8,               # opp_fast_turns
        _i8,               # atk_fast_turns
        _b1,               # wins_cmp
        _b1,               # cmp_bonus
        _i8[:],            # d_cm_dmgs
        _i8[:],            # d_cm_energy
        _i8,               # energy_cap
    )

    @njit(_sig, cache=True)
    def _calc_ttl_jit(
        start_hp,           # int — attacker hp in the initial state
        start_op_e,         # int — defender energy in the initial state
        start_turn,         # int — initial turn offset
        start_shields,      # int — attacker shields
        opp_fast_damage,    # int
        opp_fast_energy,    # int
        opp_fast_turns,     # int
        atk_fast_turns,     # int
        wins_cmp,           # bool — attacker.cmp_atk >= defender.cmp_atk
        cmp_bonus,          # bool — attacker.cmp_atk > defender.cmp_atk and
                            #        opp_fast_cd % atk_fast_cd == 0
        d_cm_dmgs,          # int64[:] — defender charged damage, ascending-
                            #            energy order (PvPoke activeChargedMoves)
        d_cm_energy,        # int64[:] — same order
        energy_cap,         # int
    ):
        n_d_cms = d_cm_energy.shape[0]
        fastest_cm_energy = 0
        if n_d_cms > 0:
            fastest_cm_energy = d_cm_energy[0]
            for n in range(1, n_d_cms):
                if d_cm_energy[n] < fastest_cm_energy:
                    fastest_cm_energy = d_cm_energy[n]

        # Preallocated LIFO stack (struct of arrays), one small allocation:
        # the far-future prune keeps it a few entries deep, and an overflow
        # returns ok=False so the caller runs the exact pure-Python loop.
        stack = np.empty((4, TTL_STACK_CAP), dtype=np.int64)
        s_hp = stack[0]
        s_e  = stack[1]
        s_t  = stack[2]
        s_sh = stack[3]
        s_hp[0] = start_hp
        s_e[0]  = start_op_e
        s_t[0]  = start_turn
        s_sh[0] = start_shields
        sp = 1

        turns_to_live = np.inf

        while sp > 0:
            sp -= 1
            c_hp      = s_hp[sp]
            c_op_e    = s_e[sp]
            c_turn    = s_t[sp]
            c_shields = s_sh[sp]

            # Prune far-future states when the attacker can still
            # survive another hit
            if c_hp > opp_fast_damage:
                if wins_cmp:
                    if c_turn > atk_fast_turns:
                        continue
                else:
                    if c_turn > atk_fast_turns + 1:
                        continue

            # Shields up → model opponent baiting with cheapest charged move
            if c_shields != 0:
                if c_op_e >= fastest_cm_energy:
                    if sp >= TTL_STACK_CAP:
                        return False, 0.0
                    s_hp[sp] = c_hp - 1          # shielded: 1 dmg
                    s_e[sp]  = c_op_e - fastest_cm_energy
                    s_t[sp]  = c_turn + 1
                    s_sh[sp] = c_shields - 1
                    sp += 1
            else:
                # No shields: check whether any charged move would KO
                for n in range(n_d_cms):
                    e = d_cm_energy[n]
                    if c_op_e >= e:
                        cm_dmg = d_cm_dmgs[n]
                        if cm_dmg >= c_hp:
                            if c_turn < turns_to_live:
                                turns_to_live = c_turn
                            if cmp_bonus:
                                turns_to_live += 1
                            break
                        if sp >= TTL_STACK_CAP:
                            return False, 0.0
                        s_hp[sp] = c_hp - cm_dmg
                        s_e[sp]  = c_op_e - e
                        s_t[sp]  = c_turn + 1
                        s_sh[sp] = c_shields
                        sp += 1

            # Would a fast move KO?
            if c_hp - opp_fast_damage <= 0:
                tt = c_turn + opp_fast_turns
                if tt < turns_to_live:
                    turns_to_live = tt
                break
            else:
                if sp >= TTL_STACK_CAP:
                    return False, 0.0
                # NO energy cap — mirrors PvPoke's turnsToLive DP and the
                # pure-Python fallback (review finding E7). energy_cap
                # stays in the signature for compile-cache stability.
                s_hp[sp] = c_hp - opp_fast_damage
                s_e[sp]  = c_op_e + opp_fast_energy
                s_t[sp]  = c_turn + opp_fast_turns
                s_sh[sp] = c_shields
                sp += 1

        return True, turns_to_live

    return _calc_ttl_jit


_near_ko_dp_jit = _make_jit()
_calc_ttl_jit = _make_ttl_jit()
