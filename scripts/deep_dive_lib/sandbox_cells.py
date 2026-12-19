"""Bake-time PvPoke sandbox scripts for a two-tier page (PLAN2 4.2, X2).

A page that bakes both policy tiers shows the strat tier by default, and a
plain pvpoke.com battle link replays PvPoke's own line, not ours. Where the
two tiers' battles differ, this module re-simulates the strat cell with
``log=True``, transcribes it into a pvpoke.com sandbox action script
(``pvpoke_sandbox.timeline_to_actions``), verifies the script OFFLINE by
running the exact URL the page will build through PvPoke's own
``Battle.js`` (node + the local ``../pvpoke`` checkout, one batch), and
keeps the scripts that replay our battle.

Scope (bounded on purpose; the page cannot carry all 4,096 spreads):

- spreads: the NAMED spreads of each moveset, in priority order
  (:func:`named_spreads`): the PvPoke-default reference, stat-product
  rank 1, then avg-score rank 1 and most-wins rank 1 on each tier
  (``tier_diff``'s ``rank1`` / ``rank1Wins``) of the analysis key, then of
  the moveset's other keys; at most :data:`MAX_NAMED_SPREADS`. The
  which-build examples are NOT here: they are computed from the replay
  blob at render time, after this runs (see the X2 CHANGELOG entry);
- cells: every (scenario, opponent) of those spreads whose score or
  leftover energy differs between the tiers (``tier_diff``'s rule), on
  every tier pair of the moveset (bait / no-bait, opponent IVs, energy
  lead, ``@51``). An equal cell gets nothing: the page shows the plain
  link there. Equal score and energy is not proof of the same battle
  (CRITIQUE2 F10); the plain link replays PvPoke's line with our result.

Payload (``state['sandbox']``; the page's ``DATA.sandbox`` is
:func:`page_payload` of it, keys renumbered to the page's movesets)::

    {"v": 1, "pvpoke": "<../pvpoke commit>",
     "ivs":  [ivIdx, ...],            # named spreads of the page
     "acts": {strat key: {ivIdx: {si*nO+oi: "<action string>"}}},
     "none": {strat key: {ivIdx: {si*nO+oi: "<code>"}}}}

The state also keeps ``ivsByMoveset`` ({moveset index: [ivIdx]}) so a
split page can name its own spreads. ``none`` codes: ``m`` mirror not
attributable, ``c`` a side with one charged move (no move-id segment),
``l`` level-cap segment, ``x`` no PvPoke species id for a side, ``v`` the
replay did not verify (or the battle could not be transcribed), ``g``
our re-sim did not reproduce the grid cell (a stale blob or a builder
bug; logged loudly). The client (PLAN2 X3) builds
``https://pvpoke.com/battle/sandbox/<cp>/<p1>/<p2>/<shields>/<focal
moves>/<opp moves>/<actions>/`` with the same pinned segments
``cmpBattleUrl`` emits (``-4-4-1-1``, move-id moves); an energy-lead key
also needs the ``<hp>/<energy>`` pair (``9999-9999/<e>-0``) before the
actions, which is how the links here were verified; the page carries ``e``
per energy-lead key as ``DATA.sandbox.e0`` (:func:`page_start_energy`,
added at render time) and ``scripts/deep_dive_sandbox.js`` builds the link.

Fails loudly (``SandboxBuildError``) when node or ``../pvpoke`` is missing
or its gamemaster differs from ours (:func:`preflight`), and when a page
had cells to link but none verified and not every refusal was structural:
a bake must not silently ship a page with no links. The check is per
moveset (a split dive ships one page per moveset), after the size cap.
"""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

from gopvpsim.battle import ENERGY_CAP, simulate
from gopvpsim.moves import get_moves, parse_types
from gopvpsim.pokemon import (LEAGUE_CAPS, Pokemon, get_pokemon_entry,
                              pvpoke_default_ivs)

import deep_dive_rendering as rendering
import pvpoke_links
import pvpoke_sandbox as S
from deep_dive_logging import get_logger
from deep_dive_lib import opponents, tier_diff
from deep_dive_lib.opponents import (parse_opponent_spec, resolve_opp_ivs,
                                     variant_ivs)
from deep_dive_lib.sweep import BattleSide, build_battle_pair, tier_policies

logger = get_logger()

SANDBOX_VERSION = 1

#: Named spreads per moveset that get scripts, in priority order
#: (:func:`named_spreads`). The bound PLAN2 4.2 asks for; the X2 measurement
#: (CHANGELOG) sized it.
MAX_NAMED_SPREADS = 8

#: Per-page cap on the serialized ``acts`` + ``none`` (PLAN2 4.2 "hard cap
#: 1 MB"): spreads are dropped from the END of the priority list until the
#: page fits, and the drop is logged.
PAGE_CAP_BYTES = 1_000_000

#: Refusals that are a property of the matchup, not a failure: a page whose
#: every candidate is one of these legitimately carries no link.
STRUCTURAL_CODES = frozenset('mclx')


class SandboxBuildError(RuntimeError):
    """The builder cannot produce trustworthy links; the bake must stop."""


def preflight(pvpoke_root=None):
    """Check the offline verifier can run; return the ``../pvpoke`` commit.

    Raises :class:`SandboxBuildError` when node is not on PATH, the
    checkout or its gamemaster is missing, or that gamemaster's pokemon /
    moves differ from the one our engine simulated with (links would be
    verified against other stats)."""
    root = Path(pvpoke_root or S.DEFAULT_PVPOKE_ROOT)
    if shutil.which('node') is None:
        raise SandboxBuildError(
            'sandbox links: node is not on PATH; the verifier runs PvPoke '
            'Battle.js under node')
    gm_path = root / 'src' / 'data' / 'gamemaster.json'
    if not gm_path.exists():
        raise SandboxBuildError(
            f'sandbox links: no PvPoke checkout at {root} ({gm_path} missing)')
    from gopvpsim.data import load_gamemaster
    ours, theirs = load_gamemaster(), S.load_gamemaster(str(root))
    if (ours.get('pokemon') != theirs.get('pokemon')
            or ours.get('moves') != theirs.get('moves')):
        raise SandboxBuildError(
            f'sandbox links: {gm_path} differs from the gamemaster this dive '
            'simulated with (pokemon or moves); update ../pvpoke or the data '
            'cache so both are the same vintage')
    out = subprocess.run(['git', '-C', str(root), 'rev-parse', 'HEAD'],
                         capture_output=True, text=True)
    return out.stdout.strip() if out.returncode == 0 else 'unknown'


def _moveset_pairs(scores, mi):
    """Tier pairs (PvPoke key, strat key) of moveset ``mi``, key order."""
    prefix = f'{mi}{rendering.SCORE_KEY_SEP}'
    return [(pk, sk) for pk, sk in tier_diff.tier_pairs(scores)
            if pk.startswith(prefix)]


def _analysis_pair(state, pairs, mi):
    """The pair whose PvPoke key is the analysis mode's PvPoke twin."""
    mode = rendering.analysis_mode(state)
    base = mode.replace(f':{tier_diff.STRAT_TIER}', '')
    want = rendering.score_key(mi, base)
    for pk, sk in pairs:
        if pk == want:
            return pk, sk
    return pairs[0]


def named_spreads(state, mi, sp_ranks, td=None):
    """Grid indices of moveset ``mi``'s named spreads, priority order,
    deduplicated, at most :data:`MAX_NAMED_SPREADS`: the PvPoke-default
    reference, stat-product rank 1 (``sp_ranks`` is the page's
    ``DATA.spRanks``), then each tier's avg-score and most-wins rank 1 on
    the analysis key, then on the moveset's other keys."""
    meta = state['moveset_data'][mi]['meta']
    out = []
    try:
        _lv, a, d, s = pvpoke_default_ivs(state['species'],
                                          league=state['league'],
                                          shadow=bool(state.get('shadow')))
        out += [i for i, m in enumerate(meta) if tuple(m[:3]) == (a, d, s)][:1]
    except (ValueError, KeyError):
        pass
    if meta:
        out.append(min(range(len(meta)), key=lambda i: sp_ranks[i]))
    scores, _energy = tier_diff.state_grids(state)
    pairs = _moveset_pairs(scores, mi)
    td = td if td is not None else tier_diff.state_tier_diff(state)
    if pairs:
        first = _analysis_pair(state, pairs, mi)
        for pk, _sk in [first] + [p for p in pairs if p != first]:
            e = td.get(pk)
            if not e:
                continue
            for field in ('rank1', 'rank1Wins'):
                out += [e[field]['pvpoke'], e[field][tier_diff.STRAT_TIER]]
    return list(dict.fromkeys(out))[:MAX_NAMED_SPREADS]


def _focal_energy(mode, fm, cms):
    """Raw starting energy of an energy-lead mode, as ``sweep._sweep_prepare``
    computes it (fast-move multiples x energy gain, capped below the
    cheapest charged move's overflow)."""
    mult = rendering.parse_energy(mode)
    if not mult:
        return 0
    cap = ENERGY_CAP - min(cm['energy'] for cm in cms)
    return min(mult * fm.get('energyGain', 0), max(0, cap))


class _Builder:
    """Per-dive caches for the re-sims (opponent sides per opp-IV mode)."""

    def __init__(self, state):
        self.state = state
        self.league = state['league']
        self.cp = LEAGUE_CAPS[self.league]
        self.fast_db, self.charged_db = get_moves()
        self.focal_mon = get_pokemon_entry(state['species'])
        self.focal_types = parse_types(self.focal_mon)
        self.focal_id = pvpoke_links.species_id(state['species'],
                                                bool(state.get('shadow')))
        self._opps = {}

    def opp(self, oi, base):
        key = (oi, base)
        if key not in self._opps:
            st = self.state
            name = st['opponent_names'][oi]
            ofast, ocharged = st['opp_movesets'][oi]
            clean, variant, shadow = parse_opponent_spec(name)
            viv = variant_ivs(clean, variant, self.league,
                              st.get('threshold_registry'))
            oa, od, os_ = viv if viv is not None else resolve_opp_ivs(
                clean, self.league, shadow, base)
            p = Pokemon.at_best_level(clean, oa, od, os_, league=self.league,
                                      shadow=shadow)
            mon = get_pokemon_entry(clean)
            side = BattleSide(clean, parse_types(mon), p.atk, p.def_, p.hp,
                              shadow, dict(self.fast_db[ofast]),
                              [dict(self.charged_db[c]) for c in ocharged],
                              mon, (oa, od, os_), p.level, 0)
            sid = pvpoke_links.species_id(clean, shadow)
            spec = (S.PokeSpec(sid, ofast, list(ocharged), ivs=(oa, od, os_),
                               level=p.level)
                    if sid and 1 <= len(ocharged) <= 3 else None)
            self._opps[key] = (side, spec)
        return self._opps[key]

    def battle(self, mi, iv, l51, mode, si, oi, tier, log):
        """Re-sim one grid cell; ``(result, bp0, bp1)``."""
        md = self.state['moveset_data'][mi]
        fast, charged = rendering.parse_moveset_label(md['label'])
        fm = dict(self.fast_db[fast])
        cms = [dict(self.charged_db[c]) for c in charged]
        a, d, s, lv, _cp, atk, dfn, hp = (md['meta_l51'] if l51
                                          else md['meta'])[iv][:8]
        base, bait = rendering.parse_mode(mode)
        focal = BattleSide(self.state['species'], self.focal_types, atk, dfn,
                           hp, bool(self.state.get('shadow')), fm, cms,
                           self.focal_mon, (a, d, s), lv,
                           _focal_energy(mode, fm, cms))
        opp_side, _spec = self.opp(oi, base)
        bp0, bp1 = build_battle_pair(focal, opp_side, self.cp)
        s_focal, s_opp = self.state['shield_scenarios'][si]
        bp0.reset_for_battle(s_focal, opponent=bp1)
        bp1.reset_for_battle(s_opp, opponent=bp0)
        pol = tier_policies(tier, bait == 'bait')
        r = simulate(bp0, bp1, charged_policy_0=pol[0],
                     charged_policy_1=pol[1],
                     mechanics=self.state.get('mechanics', 'new'), log=log)
        return r, bp0, bp1

    def focal_spec(self, mi, iv, l51):
        md = self.state['moveset_data'][mi]
        fast, charged = rendering.parse_moveset_label(md['label'])
        a, d, s, lv = (md['meta_l51'] if l51 else md['meta'])[iv][:4]
        return S.PokeSpec(self.focal_id, fast, list(charged), ivs=(a, d, s),
                          level=lv)


def _split_key(key):
    """``(moveset index, mode, l51)`` of a grid key."""
    l51 = key.endswith(rendering.SCORE_KEY_L51_SUFFIX)
    base = key[:-len(rendering.SCORE_KEY_L51_SUFFIX)] if l51 else key
    mi, mode = base.split(rendering.SCORE_KEY_SEP, 1)
    return int(mi), mode, l51


def _differing(pv, st, pe, se, iv, n_cells):
    """Cell offsets ``si*nO+oi`` of spread ``iv`` whose score or energy
    differs between the tiers (``tier_diff.pair_diff``'s rule)."""
    lo = iv * n_cells
    out = []
    for c in range(n_cells):
        if pv[lo + c] != st[lo + c] or (
                pe is not None and se is not None
                and pe[lo + c] != se[lo + c]):
            out.append(c)
    return out


def _put(tree, key, iv, cell, value):
    tree.setdefault(key, {}).setdefault(str(iv), {})[str(cell)] = value


class _Replayed:
    """What :func:`pvpoke_sandbox.replay_mismatches` reads of a battle
    result (both sides' scores, ending HP and energy), small enough to
    send back from a pool worker."""

    def __init__(self, r):
        self.scores = (r.pvpoke_score(0), r.pvpoke_score(1))
        self.hp_remaining = r.hp_remaining
        self.energy_remaining = r.energy_remaining

    def pvpoke_score(self, player):
        return self.scores[player]


def _cell(b, task):
    """Re-sim one candidate cell on both tiers and build its sandbox URL.

    ``(code, detail)`` for a refusal (``detail`` is the transcription
    error behind a ``v``, else None), or ``(None, (url, replayed, stages,
    action string))`` for a URL to verify."""
    mi, iv, l51, mode, pmode, si, oi, s_at, p_at, se_at, pe_at = task
    r, bp0, bp1 = b.battle(mi, iv, l51, mode, si, oi, tier_diff.STRAT_TIER,
                           True)
    rp, _p0, _p1 = b.battle(mi, iv, l51, pmode, si, oi, 'pvpoke', False)
    if (round(r.pvpoke_score(0)) != s_at
            or round(rp.pvpoke_score(0)) != p_at
            or (se_at is not None and r.energy_remaining[0] != se_at)
            or (pe_at is not None and rp.energy_remaining[0] != pe_at)):
        return 'g', None
    _o, ospec = b.opp(oi, rendering.parse_mode(mode)[0])
    if ospec is None:
        return 'x', None
    try:
        a_list, _auto = S.timeline_to_actions(
            r, bp0, bp1, partial_buffs=S.PAGE_LINK_PARTIAL_BUFFS)
        fspec = b.focal_spec(mi, iv, l51)
        e0 = bp0.initial_energy
        if e0:
            fspec.start_hp, fspec.start_energy = 'full', e0
            ospec = S.PokeSpec(**{**ospec.__dict__, 'start_hp': 'full',
                                  'start_energy': 0})
        url = S.sandbox_url(b.cp, fspec, ospec,
                            b.state['shield_scenarios'][si], a_list,
                            move_ids=True)
    except S.SandboxLinkRefused as e:
        return e.code, None
    except ValueError as e:
        return 'v', str(e)
    stages = [SimpleNamespace(atk_stage=p.atk_stage, def_stage=p.def_stage)
              for p in (bp0, bp1)]
    return None, (url, _Replayed(r), stages, S.action_str(a_list))


#: The state keys :class:`_Builder` reads; a pool worker gets only these
#: (and of each moveset only its label and spread tables).
_BUILDER_KEYS = ('species', 'league', 'shadow', 'opponent_names',
                 'opp_movesets', 'threshold_registry', 'shield_scenarios',
                 'mechanics')
_MOVESET_KEYS = ('label', 'meta', 'meta_l51')

#: Fewer cells than this re-sim in the parent: they take a fraction of a
#: second there (~0.2-4 ms a cell), about what sending the state to the
#: workers costs.
POOL_MIN_CELLS = 256

_worker_builder = {}


def _cells_init(slim, variants):
    # ``parse_opponent_spec`` reads the process-local variant registry: a
    # worker that has not run a slayer round has none, and a moveset
    # variant's display name ('Swalot (Mud Shot / Sludge+Ice Beam)') then
    # reads as a species.
    opponents._OPPONENT_VARIANT_REGISTRY.update(variants)
    _worker_builder['b'] = _Builder(slim)


def _cells_task(item):
    start, chunk = item
    b = _worker_builder['b']
    return start, [_cell(b, t) for t in chunk]


def _pool_size():
    """Worker count of the dive's long-lived pool, or None without one."""
    from deep_dive_lib import sweep
    return sweep._shared_pool[0] if sweep._shared_pool is not None else None


def _run_cells(state, b, tasks, procs):
    """:func:`_cell` of every task, in task order: on the dive's
    long-lived pool when one is alive (or as priority tasks beside
    background sweeps) and there are at least :data:`POOL_MIN_CELLS`,
    else serially here. Every cell's battles are
    independent and deterministic, so where they run changes nothing."""
    from deep_dive_lib import sweep
    if (len(tasks) < POOL_MIN_CELLS
            or (procs is None and sweep._background is None)):
        return [_cell(b, t) for t in tasks]
    slim = {k: state[k] for k in _BUILDER_KEYS if k in state}
    slim['moveset_data'] = [{k: md[k] for k in _MOVESET_KEYS if k in md}
                            for md in state['moveset_data']]
    # A few chunks per worker balance the load; a chunk per cell would
    # pay a round trip per two battles.
    n_chunks = 4 * (procs or os.cpu_count() or 1)
    size = max(1, -(-len(tasks) // n_chunks))
    items = [(i, tasks[i:i + size]) for i in range(0, len(tasks), size)]
    out = [None] * len(tasks)
    variants = dict(opponents._OPPONENT_VARIANT_REGISTRY)
    for start, res in sweep.pool_imap_unordered(procs, _cells_init,
                                                (slim, variants),
                                                _cells_task, items):
        out[start:start + len(res)] = res
    return out


def build(state, sp_ranks_by_moveset, *, pvpoke_root=None, commit=None):
    """``state['sandbox']`` for a two-tier state (module docstring), or
    None for a single-tier one. ``sp_ranks_by_moveset[mi]`` is the
    ``DATA.spRanks`` list of moveset ``mi``'s grid. ``commit`` skips the
    preflight (the caller already ran it). Logs links, refusals, bytes
    and seconds."""
    scores, energy = tier_diff.state_grids(state)
    if not tier_diff.tier_pairs(scores):
        logger.info('  Sandbox links: single-tier dive, nothing to link')
        return None
    if commit is None:
        commit = preflight(pvpoke_root)
    t0 = time.time()
    b = _Builder(state)
    if b.focal_id is None:
        raise SandboxBuildError(
            f'sandbox links: no PvPoke species id for {state["species"]}')
    td = tier_diff.state_tier_diff(state)
    n_opp = len(state['opponent_names'])
    n_cells = len(state['shield_scenarios']) * n_opp
    acts, none, ivs_by_ms = {}, {}, {}
    pending = []   # (strat key, iv, cell, url, result, stages, actions)
    # A cell's battle depends only on the focal's stats, the mode and the
    # cell: an @51 grid whose spread did not move (a best-buddy no-op dive
    # embeds one) repeats its L50 twin's battles, so those are not re-simmed
    # or re-verified but copied. {battle key: (strat key, iv, cell)}.
    seen, copies = {}, []
    keys, tasks = [], []   # cells to re-sim, in enumeration order
    n_cand = {}    # moveset index -> differing named cells (before the cap)
    for mi in range(len(state['moveset_data'])):
        pairs = _moveset_pairs(scores, mi)
        if not pairs:
            continue
        named = named_spreads(state, mi, sp_ranks_by_moveset[mi], td)
        ivs_by_ms[mi] = named
        for pk, sk in pairs:
            _mi, mode, l51 = _split_key(sk)
            _pmi, pmode, _l = _split_key(pk)
            pv, st = scores[pk], scores[sk]
            pe, se = energy.get(pk), energy.get(sk)
            meta = state['moveset_data'][mi]['meta_l51' if l51 else 'meta']
            for iv in named:
                for cell in _differing(pv, st, pe, se, iv, n_cells):
                    n_cand[mi] = n_cand.get(mi, 0) + 1
                    si, oi = divmod(cell, n_opp)
                    at = iv * n_cells + cell
                    bkey = (mi, mode, tuple(meta[iv][:8]), cell, st[at],
                            pv[at], None if se is None else se[at],
                            None if pe is None else pe[at])
                    if bkey in seen:
                        copies.append(((sk, iv, cell), seen[bkey]))
                        continue
                    seen[bkey] = (sk, iv, cell)
                    keys.append((sk, iv, cell))
                    tasks.append((mi, iv, l51, mode, pmode, si, oi, st[at],
                                  pv[at], None if se is None else se[at],
                                  None if pe is None else pe[at]))
    procs = _pool_size()
    for (sk, iv, cell), (code, got) in zip(keys, _run_cells(state, b, tasks,
                                                            procs)):
        if code is not None:
            if got is not None:
                logger.debug(f'    sandbox: {sk} iv {iv} cell {cell} '
                             f'not transcribable: {got}')
            _put(none, sk, iv, cell, code)
            continue
        url, replayed, stages, act = got
        pending.append((sk, iv, cell, url, replayed, stages, act))
    t_sim = time.time() - t0
    t1 = time.time()
    reps = S.verify_urls([p[3] for p in pending], pvpoke_root=pvpoke_root,
                         processes=procs or 1)
    t_verify = time.time() - t1
    for (sk, iv, cell, _url, r, stages, act), rep in zip(pending, reps):
        if S.replay_mismatches(rep, r, *stages):
            _put(none, sk, iv, cell, 'v')
        else:
            _put(acts, sk, iv, cell, act)
    for (sk, iv, cell), (sk0, iv0, cell0) in copies:
        for tree in (acts, none):
            v = tree.get(sk0, {}).get(str(iv0), {}).get(str(cell0))
            if v is not None:
                _put(tree, sk, iv, cell, v)
    out = {'v': SANDBOX_VERSION, 'pvpoke': commit,
           'ivs': sorted({i for v in ivs_by_ms.values() for i in v}),
           'ivsByMoveset': ivs_by_ms, 'acts': acts, 'none': none}
    for mi in list(ivs_by_ms):
        _cap_moveset(out, mi)
    _report(out, n_cand, t_sim, t_verify)
    return out


def _moveset_keys(tree, mi):
    prefix = f'{mi}{rendering.SCORE_KEY_SEP}'
    return [k for k in tree if k.startswith(prefix)]


def _moveset_bytes(out, mi):
    return sum(len(json.dumps(out[t][k], separators=(',', ':')))
               for t in ('acts', 'none') for k in _moveset_keys(out[t], mi))


def _cap_moveset(out, mi):
    """Drop moveset ``mi``'s spreads from the end of its priority list
    until its scripts fit :data:`PAGE_CAP_BYTES`; log each drop."""
    named = out['ivsByMoveset'][mi]
    while named and _moveset_bytes(out, mi) > PAGE_CAP_BYTES:
        iv = named.pop()
        for t in ('acts', 'none'):
            for k in _moveset_keys(out[t], mi):
                out[t][k].pop(str(iv), None)
        logger.warning(f'  Sandbox links: moveset {mi} over '
                       f'{PAGE_CAP_BYTES} bytes, dropped spread {iv}')
    out['ivs'] = sorted({i for v in out['ivsByMoveset'].values() for i in v})


def _count(tree):
    return sum(len(c) for k in tree.values() for c in k.values())


def _codes(tree):
    from collections import Counter
    return Counter(code for k in tree.values() for c in k.values()
                   for code in c.values())


def _report(out, n_cand, t_sim, t_verify):
    """Log the build; raise when a moveset (one split page) had differing
    named cells and ships no verified link, unless every cell it still
    carries was refused for a structural reason (a cap that dropped all
    its spreads leaves none, and raises too). ``n_cand`` is
    {moveset index: differing named cells}."""
    n_links = _count(out['acts'])
    codes = _codes(out['none'])
    size = len(json.dumps({'acts': out['acts'], 'none': out['none']},
                          separators=(',', ':')))
    logger.info(f'  Sandbox links: {n_links} verified of '
                f'{sum(n_cand.values())} differing '
                f'named cells; refused {dict(sorted(codes.items()))}; '
                f'{size} bytes; re-sim {t_sim:.1f}s, verify {t_verify:.1f}s')
    if codes.get('g'):
        logger.warning(f"  Sandbox links: {codes['g']} cells did not re-sim "
                       'to their grid value (stale blob or builder bug)')
    for mi, n in sorted(n_cand.items()):
        acts = {k: out['acts'][k] for k in _moveset_keys(out['acts'], mi)}
        ms_codes = _codes({k: out['none'][k]
                           for k in _moveset_keys(out['none'], mi)})
        if (n and not _count(acts)
                and (not ms_codes or set(ms_codes) - STRUCTURAL_CODES)):
            raise SandboxBuildError(
                f'sandbox links: moveset {mi} has {n} differing named cells '
                f'and no link verified (refusals {dict(ms_codes)}); refusing '
                'to ship a page without links')


def page_start_energy(acts, moveset_data):
    """``{strat key: focal start energy}`` for each energy-lead key of a
    page's ``acts`` (page-local keys, ``moveset_data`` in page order): the
    value :func:`_focal_energy` gives the re-sim, so the page's sandbox URL
    carries the ``9999-9999/<e>-0`` pair the builder verified (PLAN2 X3).
    Keys without an energy lead are left out."""
    fast_db, charged_db = get_moves()
    out = {}
    for key in acts:
        mi, mode, _l51 = _split_key(key)
        if not rendering.parse_energy(mode):
            continue
        fast, charged = rendering.parse_moveset_label(moveset_data[mi]['label'])
        out[key] = _focal_energy(mode, fast_db[fast],
                                 [charged_db[c] for c in charged])
    return out


def page_payload(sandbox, movesets):
    """``DATA.sandbox`` of a page embedding the dive's ``movesets`` (global
    indices, page order): their keys renumbered to page-local indices.
    None when the dive has no sandbox data."""
    if not sandbox:
        return None
    local = {mi: li for li, mi in enumerate(movesets)}

    def renumber(tree):
        out = {}
        for key, v in tree.items():
            mi, rest = key.split(rendering.SCORE_KEY_SEP, 1)
            if int(mi) in local:
                out[f'{local[int(mi)]}{rendering.SCORE_KEY_SEP}{rest}'] = v
        return out

    by_ms = sandbox.get('ivsByMoveset') or {}
    return {'v': sandbox['v'], 'pvpoke': sandbox['pvpoke'],
            'ivs': sorted({i for mi in movesets for i in by_ms.get(mi, [])}),
            'acts': renumber(sandbox['acts']),
            'none': renumber(sandbox['none'])}
