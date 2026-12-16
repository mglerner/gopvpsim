"""The MIRROR POPULATION: the focal's own species as extra opponent columns.

docs/expert_verdict_plan.md "Mirror population: decision of record" is the
decision record (Michael, 2026-09-22). "The mirrors I will meet" are:

(1) PvPoke's rank-ordered IV list for the focal, top :data:`N_RANK`
    (``gopvpsim.pokemon.iv_rank``: stat product descending, IV sum as the
    tiebreak -- PvPoke's own ordering, so the list is bulk-first by
    construction), for the focal's form and, when the pool carries it, the
    other shadow form too;
(2) the page's OWN builds -- each named build's most-winning member under
    every live Build-criteria preset, plus SP1 (stat-product rank 1 on the
    arm's grid) -- because that is what readers build once the page exists.

Each member is an opponent with EXPLICIT IVs at its best level under the
league cap, with the pool's moveset for that form (the same moveset the
pool's own mirror column uses). The opp-IV modes do not apply -- the IVs are
the point -- so each arm is swept once per BAIT mode and nothing else.

Vocabulary (per document):

- Arm: one moveset of the blob (``state['moveset_data'][arm]``).
- Member: one (form, IV spread) in the population. Deduplicated: a spread
  that is both rank-list #1 and SP1 is ONE member with two source tags.
- Source tag: 'pvpoke_rank' (the rank list), 'build:<role>' (a build's
  most-winning member; role is primary / fork / rank1), 'sp1'.
- SP1: the arm grid's stat-product rank 1 (``deep_dive_builds.build_ctx``'s
  ``sp_rank``), which is the rank list's #1 unless the dive floors its IVs.
- CMP (charge-move priority): decided by the PRE-shadow attack
  (``battle.BattlePokemon.cmp_atk``), so every member carries ``raw_atk``.

Schema (``state['mirror_population']``, version :data:`SCHEMA_VERSION`)::

    {'version': 1, 'n_rank': 20, 'level': 'l50', 'render_mode': 'pvpoke',
     'bait_modes': {'bait': 'pvpoke', 'nobait': 'pvpoke:nobait'},
     'engine_hash': str, 'gamemaster_hash': str,
     'members': [{'name', 'species', 'shadow', 'ivs': (a, d, s), 'level',
                  'cp', 'atk', 'def_', 'hp', 'raw_atk', 'rank',
                  'fast', 'charged'}, ...],
     'arms': [{'members': [member index, ...],        # this arm's columns
               'tags': [[source tag, ...], ...],      # parallel to members
               'builds': {preset: {role: member index}},
               'sp1': member index, 'rank1': member index,
               'scores': {'bait': int16 (n_iv, n_sc, M),
                          'nobait': int16 (n_iv, n_sc, M)}}, ...]}

``render_mode`` is the page's analysis grid (:func:`render_mode`) and
``bait_modes`` the swept modes, both on the analysis tier: on a strat
analysis they carry ``:pogodives`` and both seats play the strat.

``scores[b][i, si, j]`` is the focal spread ``i`` (the arm's grid, in the
same order as ``moveset_data[arm]['meta']``) against member
``arms[arm]['members'][j]`` in shield scenario ``si``, from the FOCAL's seat
(row = the focal under the analysis tier's policy with that bait mode,
column = the opponent AI, which always baits). There is no antisymmetry: (i vs j) and (j vs i) are
two different fights.

Only the league cap ('l50') is swept. A best-buddy (L51) page keeps the
cohort paragraph (see ``deep_dive_builds.population_facts``).
"""
import copy
import os
import time

import numpy as np

from gopvpsim.pokemon import Pokemon, iv_rank

from deep_dive_logging import get_logger

logger = get_logger()

SCHEMA_VERSION = 1
N_RANK = 20
LEVEL = 'l50'


def render_mode(state):
    """The mode the builds are computed at, exactly as the page computes
    them: the page's section reads the analysis grid
    (deep_dive_rendering.analysis_page_mode, which deep_dive passes to
    deep_dive_which_build.prepare; 'pvpoke' for a blob without a recorded
    analysis mode). The bake sweeps the same tier."""
    from deep_dive_rendering import analysis_page_mode
    return analysis_page_mode(state)

# The best-buddy level: on a dive whose page carries a best-buddy (L51)
# which-build section, the selection also computes each arm's brief and
# builds at this level, for that pass and the speculative page render.
LEVEL_BB = 'l51'
# brief.compute_brief quotes the blob's basename in its provenance fields;
# the blob does not exist yet when the population is chosen. Nothing the
# builds read depends on it.
PRE_RENDER_BLOB = 'pre-render-mirror-population'

# The brief facts each arm's builds were computed from, kept for
# deep_dive_which_build.prepare's pass at the same mode and level on the
# same state, which would otherwise compute the same brief again: only
# the two provenance fields quoting the blob differ (see take_brief).
# ``facts`` maps ``(level, arm)`` to an untouched copy of its compute_brief
# output.
_BRIEFS = {'state': None, 'facts': {}}


# Each arm's dive-card spreads and Build-criteria presets as the selection's
# builds give them (deep_dive_which_build.card_specs and the preset keys),
# for deep_dive's speculative split-page render, which checks them against
# the render's own before it uses a page (see deep_dive._speculate_pages).
# ``l51`` maps an arm to its card specs at LEVEL_BB, on a best-buddy dive.
_EARLY = {'state': None, 'inputs': {}, 'l51': {}}


def bb_section_active(state):
    """deep_dive._bb_section_active: the page renders a best-buddy (L51)
    which-build section. Read in the parent only (a worker's trimmed state
    may hide ``meta_l51``)."""
    bb = state.get('best_buddy')
    md = state.get('moveset_data') or []
    return bool(bb and bb.get('active') and not bb.get('noop')
                and md and md[0].get('meta_l51'))


def early_inputs(state):
    """``{arm: (card specs, preset keys)}`` from this state's selection, for
    every arm whose builds computed; None when the selection did not run on
    this state."""
    if _EARLY['state'] is not state:
        return None
    return dict(_EARLY['inputs'])


def early_cards_l51(state):
    """``{arm: card specs at LEVEL_BB}`` from this state's selection, for
    every arm whose best-buddy builds computed; None when the selection did
    not run on this state."""
    if _EARLY['state'] is not state:
        return None
    return dict(_EARLY['l51'])


def _keep_early(state, arm, early, level=LEVEL):
    if _EARLY['state'] is not state:
        _EARLY['state'] = state
        _EARLY['inputs'] = {}
        _EARLY['l51'] = {}
    if early is not None:
        _EARLY['inputs' if level == LEVEL else 'l51'][arm] = early


def _keep_brief(state, arm, facts, level=LEVEL):
    if _BRIEFS['state'] is not state:
        _BRIEFS['state'] = state
        _BRIEFS['facts'] = {}
    _BRIEFS['facts'][(level, arm)] = facts


def take_brief(state, arm, blob_path, mode, level):
    """``brief.compute_brief(state, arm, blob_path, mode=mode,
    level=level)`` as the selection computed it for this state, with the
    blob's name and date filled in; None when the selection kept none for
    this arm, mode and level. Each kept brief is handed out once."""
    import deep_dive_brief as brief
    if (mode != render_mode(state) or level not in (LEVEL, LEVEL_BB)
            or _BRIEFS['state'] is not state):
        return None
    facts = _BRIEFS['facts'].pop((level, arm), None)
    if facts is None:
        return None
    # compute_brief uses blob_path only for these two fields (and in guard
    # messages, which a kept brief did not raise).
    facts['header']['blob'] = os.path.basename(blob_path)
    facts['header']['blob_date'] = brief._blob_date(blob_path)
    return facts


def form_name(species, shadow):
    return species + (' (Shadow)' if shadow else '')


def pool_forms(state):
    """``[(shadow, pool name or None, (fast, charged))]``, focal form first.

    The focal's form always; the other shadow form only when the pool
    carries it under its plain name. The moveset is the pool entry's (the
    one the pool's own mirror column is simmed with); a focal form missing
    from the pool falls back to PvPoke's default moveset for it.
    """
    species, shadow = state['species'], bool(state['shadow'])
    names = state['opponent_names']
    movesets = state.get('opp_movesets') or []
    out = []
    for sh in (shadow, not shadow):
        nm = form_name(species, sh)
        if nm in names and len(movesets) == len(names):
            fast, charged = movesets[names.index(nm)]
            out.append((sh, nm, (fast, list(charged))))
        elif sh == shadow:
            from gopvpsim.data import get_default_moveset
            try:
                fast, charged = get_default_moveset(
                    species, league=state['league'], shadow=sh,
                    cup=state.get('cup'))
            except (KeyError, ValueError) as e:
                logger.warning(f"  Mirror population: no moveset for "
                               f"{nm} ({e}); skipped")
                return []
            out.append((sh, None, (fast, list(charged))))
    return out


def arm_build_members(state, arm):
    """The page's own build members for one arm, as grid indices.

    ``{'sp1': idx, 'builds': {preset: {role: idx}}}``; ``builds`` is empty
    when the arm's brief fails a guard (the page then has no builds for it
    either). Computed with the page's own call, ``compute_builds`` at the
    section's mode and the league cap.
    """
    res, guard, facts, early = _arm_builds(state, arm)
    _log_guard(arm, guard)
    if facts is not None:
        _keep_brief(state, arm, facts)
    _keep_early(state, arm, early)
    return res


def _keep_bb(state, arm, got):
    """Keep one arm's :func:`_arm_builds_bb` result."""
    facts, cards = got
    if facts is not None:
        _keep_brief(state, arm, facts, LEVEL_BB)
    _keep_early(state, arm, cards, LEVEL_BB)


def _arm_builds_bb(state, arm):
    """One arm's brief and dive-card specs at LEVEL_BB, as the page's
    best-buddy which-build pass computes them: ``(untouched copy of the
    brief facts or None, card specs or None)``; ``(None, None)`` when the
    brief fails a guard (that pass then computes and logs it itself). The
    builds at this level do not read the mirror population (it is swept at
    LEVEL only: deep_dive_builds.population_arm)."""
    import deep_dive_brief as brief
    import deep_dive_builds as builds
    try:
        facts = brief.compute_brief(state, arm, PRE_RENDER_BLOB,
                                    mode=render_mode(state), level=LEVEL_BB)
        kept = copy.deepcopy(facts)
        res = builds.compute_builds(state, arm, mode=render_mode(state),
                                    level=LEVEL_BB, facts=facts)
    except brief.GuardError:
        return None, None
    try:
        import deep_dive_which_build as which_build
        cards = which_build.card_specs(facts, res)
    except Exception:                                    # noqa: BLE001
        # Only a speculative render reads it, and none is made without it.
        cards = None
    return kept, cards


def _arm_builds(state, arm):
    """:func:`arm_build_members` without the log line: ``(result, guard
    message or None, brief facts or None, (card specs, preset keys) or
    None)``, so a worker's guard failure is logged by the parent in arm
    order. The facts are a copy taken before compute_builds sees them."""
    import deep_dive_brief as brief
    import deep_dive_builds as builds
    ctx = builds.build_ctx(state, arm, mode=render_mode(state), level=LEVEL)
    sp1 = int(np.argmin(ctx['sp_rank']))
    try:
        facts = brief.compute_brief(state, arm, PRE_RENDER_BLOB,
                                    mode=render_mode(state), level=LEVEL)
        kept = copy.deepcopy(facts)
        res = builds.compute_builds(state, arm, mode=render_mode(state),
                                    level=LEVEL, facts=facts)
    except brief.GuardError as e:
        return ({'sp1': sp1, 'builds': {}}, f"{type(e).__name__}: {e}",
                None, None)
    out = {}
    for key, block in res['presets'].items():
        out[key] = {b['role']: int(b['most_winning_member']['idx'])
                    for b in block['builds']}
    try:
        import deep_dive_which_build as which_build
        early = (which_build.card_specs(facts, res), list(res['presets']))
    except Exception:                                    # noqa: BLE001
        # Only a speculative render reads it, and none is made without it.
        early = None
    return {'sp1': sp1, 'builds': out}, None, kept, early


def _log_guard(arm, guard):
    if guard is not None:
        logger.warning(f"  Mirror population: moveset {arm + 1} has no "
                       f"builds ({guard}); rank list and SP1 only")


# What one arm's builds read of ``moveset_data`` (level LEVEL, mode
# render_mode(state)): its own label, meta, meta_l51, every scores mode and the
# render_mode(state) entry of its scores_l51 and energy (the brief's floor prints
# the level-51 cut and the energy note beside it), and each other arm's
# label, meta, meta_l51 and scores[render_mode(state)] (deep_dive_brief.
# compute_brief's cross-arm holds), as deep_dive_which_build's parallel
# pass trims it for the same brief. A worker gets only that; every other
# key is present but raises _Trimmed.Missing when read, and the parent then
# computes that arm itself, so a read this list misses costs time, never a
# value.
_ARM_KEYS = ('label', 'meta', 'meta_l51')
_ARM_EXTRA = ('scores_l51', 'energy')


class _Trimmed(dict):
    """A dict whose ``dropped`` keys exist but may not be read: any access
    to one, or any walk over the whole dict, raises :class:`Missing`. It is
    a BaseException, so neither an ``except KeyError`` default nor an
    ``except Exception`` fallback (deep_dive_brief._l51_view) can stand in
    for the value it hides."""

    class Missing(BaseException):
        pass

    def __init__(self, kept, dropped):
        dict.__init__(self, kept)
        self.dropped = frozenset(dropped)

    def _check(self, k):
        if k in self.dropped:
            raise _Trimmed.Missing(k)

    def __getitem__(self, k):
        self._check(k)
        return dict.__getitem__(self, k)

    def get(self, k, default=None):
        self._check(k)
        return dict.get(self, k, default)

    def __contains__(self, k):
        self._check(k)
        return dict.__contains__(self, k)

    def _walk(self, *a, **kw):
        raise _Trimmed.Missing('<whole dict>')

    __iter__ = __len__ = keys = values = items = copy = _walk
    __eq__ = __ne__ = __reduce__ = __reduce_ex__ = _walk
    pop = popitem = setdefault = update = __setitem__ = __delitem__ = _walk


def trimmed_state(shared, own, arm):
    """The worker-side state :func:`trim_state` describes, for ``arm``:
    ``(state, registry)``. Every key the payload left out is present but
    raises :class:`_Trimmed.Missing` when read."""
    import pickle
    top, entries, registry, skey = pickle.loads(shared)
    own_modes, own_extra = pickle.loads(own)
    md = []
    for k, (kept, dropped, modes, dropped_modes) in enumerate(entries):
        modes = dict(modes)
        if k == arm:
            # The arm's own scores in their original mode order.
            modes = {m: (modes[m] if v is None else v) for m, v in own_modes}
        kept = dict(kept)
        kept[skey] = (modes if k == arm
                      else _Trimmed(modes, dropped_modes))
        if k == arm:
            for key, (extra, extra_dropped) in own_extra.items():
                kept[key] = _Trimmed(extra, extra_dropped)
            dropped = [d for d in dropped if d not in own_extra]
        md.append(_Trimmed(kept, dropped))
    state = dict(top)
    state['moveset_data'] = md
    return state, registry


def run_on_trimmed(registry, fn, *args):
    """``fn(*args)`` against the parent's opponent-variant registry, with
    this process's list->array memo cleared afterwards. Returns None when
    the code read a trimmed key."""
    import deep_dive_brief as brief
    from deep_dive_lib import opponents
    reg = opponents._OPPONENT_VARIANT_REGISTRY
    saved = dict(reg)
    reg.clear()
    reg.update(registry)
    try:
        return fn(*args)
    except _Trimmed.Missing:
        return None
    finally:
        reg.clear()
        reg.update(saved)
        # The memo pins the lists it converted; these are this task's.
        brief._LIST_ARRAY_CACHE.clear()


def _arm_job(shared, own, arm):
    """Worker side of :func:`_all_arm_builds`: one arm's ``_arm_builds`` on
    the trimmed state, run against the parent's opponent-variant registry.
    Returns ``(result, guard, facts)``, or None when the code read a
    trimmed key."""
    state, registry = trimmed_state(shared, own, arm)
    return run_on_trimmed(registry, _arm_builds, state, arm)


def _arm_job_bb(shared, own, arm):
    """:func:`_arm_job` for :func:`_arm_builds_bb`, on a state trimmed at
    LEVEL_BB (:func:`_trim_bb`)."""
    state, registry = trimmed_state(shared, own, arm)
    return run_on_trimmed(registry, _arm_builds_bb, state, arm)


def _trim_bb(state):
    """:func:`trim_state` at LEVEL_BB, as deep_dive_which_build's parallel
    pass trims it for the same brief."""
    return trim_state(state, render_mode(state), 'scores_l51',
                      ('label', 'meta', 'meta_l51'), ('scores', 'energy'))


_ARM_SHARED = None      # worker side: the shared payload of _arm_init


def _arm_init(shared):
    global _ARM_SHARED
    _ARM_SHARED = shared


def _arm_task(item):
    """Priority-task form of :func:`_arm_job` (``level`` LEVEL) or
    :func:`_arm_job_bb` (LEVEL_BB, against the second shared payload):
    ``(arm, level, its result)``."""
    own, arm, level = item
    if level == LEVEL:
        return arm, level, _arm_job(_ARM_SHARED[0], own, arm)
    return arm, level, _arm_job_bb(_ARM_SHARED[1], own, arm)


def trim_state(state, mode, skey='scores', keep=_ARM_KEYS,
               own_extra=_ARM_EXTRA):
    """``(shared, [own per arm])``, pickled: the whole state but
    ``moveset_data``, plus each arm's ``keep`` keys (those it has) and
    ``skey[mode]``, and, per arm, its other ``skey`` modes and the
    ``[mode]`` entry of each ``own_extra`` key it has
    (:func:`trimmed_state` puts them back for the arm a task computes)."""
    import pickle
    from deep_dive_lib import opponents
    top = {k: v for k, v in state.items() if k != 'moveset_data'}
    entries, own = [], []
    for data in state['moveset_data']:
        scores = data[skey]
        kept = {k: data[k] for k in keep if k in data}
        entries.append((kept,
                        [k for k in data if k not in kept and k != skey],
                        {mode: scores[mode]},
                        [m for m in scores if m != mode]))
        extra = {k: ({mode: data[k][mode]},
                     [m for m in data[k] if m != mode])
                 for k in own_extra if k in data and mode in data[k]}
        own.append(([(m, None if m == mode else v)
                     for m, v in scores.items()], extra))
    hp = pickle.HIGHEST_PROTOCOL
    shared = pickle.dumps(
        (top, entries, dict(opponents._OPPONENT_VARIANT_REGISTRY), skey),
        protocol=hp)
    return shared, [pickle.dumps(o, protocol=hp) for o in own]


def _all_arm_builds(state):
    """``[arm_build_members(state, arm) for arm in ...]``, the arms after
    the first on the dive's long-lived worker pool when one is alive and
    idle (spawn/forkserver dives); same results, same warnings in arm
    order as the serial loop."""
    from deep_dive_lib import sweep
    n = len(state['moveset_data'])
    _BRIEFS['state'], _BRIEFS['facts'] = state, {}
    _EARLY['state'], _EARLY['inputs'], _EARLY['l51'] = state, {}, {}
    # On a best-buddy dive every arm's LEVEL_BB brief and card specs are
    # computed beside its builds. Nothing here reads them: the page's
    # best-buddy which-build pass (take_brief) and deep_dive's speculative
    # page render (early_cards_l51) do.
    bb = bb_section_active(state)
    if sweep._background is not None:
        # Sweeps fill the pool (bake's rank columns): every arm runs as a
        # priority task ahead of their chunks, while the parent feeds and
        # merges them.
        shared, own = trim_state(state, render_mode(state))
        items = [(own[arm], arm, LEVEL) for arm in range(n)]
        n_parent = 0
        shared_bb = None
        if bb:
            shared_bb, own_bb = _trim_bb(state)
            items += [(own_bb[arm], arm, LEVEL_BB) for arm in range(n)]
        got = {(arm, level): r for arm, level, r in sweep.pool_imap_unordered(
            None, _arm_init, ((shared, shared_bb),), _arm_task, items)}
        out = []
        for arm in range(n):
            r = got[(arm, LEVEL)]
            if r is None:
                n_parent += 1
                out.append(arm_build_members(state, arm))
            else:
                _log_guard(arm, r[1])
                if r[2] is not None:
                    _keep_brief(state, arm, r[2])
                _keep_early(state, arm, r[3])
                out.append(r[0])
            if bb:
                r = got[(arm, LEVEL_BB)]
                n_parent += r is None
                _keep_bb(state, arm,
                         _arm_builds_bb(state, arm) if r is None else r)
        _log_arm_split(len(items), n_parent)
        return out
    pool = sweep._shared_pool[1] if sweep._shared_pool is not None else None
    if n < 2 or pool is None or sweep._background is not None:
        out = [arm_build_members(state, arm) for arm in range(n)]
        if bb:
            for arm in range(n):
                _keep_bb(state, arm, _arm_builds_bb(state, arm))
        return out
    shared, own = trim_state(state, render_mode(state))
    jobs = [pool.apply_async(_arm_job, (shared, own[arm], arm))
            for arm in range(1, n)]
    jobs_bb = []
    if bb:
        shared_bb, own_bb = _trim_bb(state)
        jobs_bb = [pool.apply_async(_arm_job_bb,
                                    (shared_bb, own_bb[arm], arm))
                   for arm in range(n)]
    out = [arm_build_members(state, 0)]
    n_parent = 0
    for arm in range(1, n):
        got = jobs[arm - 1].get()
        if got is None:
            n_parent += 1
            out.append(arm_build_members(state, arm))
            continue
        _log_guard(arm, got[1])
        if got[2] is not None:
            _keep_brief(state, arm, got[2])
        _keep_early(state, arm, got[3])
        out.append(got[0])
    for arm, job in enumerate(jobs_bb):
        got = job.get()
        n_parent += got is None
        _keep_bb(state, arm,
                 _arm_builds_bb(state, arm) if got is None else got)
    _log_arm_split(len(jobs) + len(jobs_bb), n_parent)
    return out


def _log_arm_split(n_tasks, n_parent):
    logger.info(f"  Arm builds: {n_tasks - n_parent} of {n_tasks} on the "
                f"pool, {n_parent} recomputed in the parent")


def _member(species, shadow, ivs, league, name, moveset, rank):
    a, d, s = (int(v) for v in ivs)
    p = Pokemon.at_best_level(species, a, d, s, league=league, shadow=shadow)
    return {'name': name or form_name(species, shadow),
            'species': species, 'shadow': bool(shadow), 'ivs': (a, d, s),
            'level': float(p.level), 'cp': int(p.cp),
            'atk': float(p.atk), 'def_': float(p.def_), 'hp': int(p.hp),
            'raw_atk': float(p.raw_atk), 'rank': rank,
            'fast': moveset[0], 'charged': list(moveset[1])}


def select_population(state, arm_builds, n_rank=N_RANK):
    """The member table and each arm's columns. No simulation.

    ``arm_builds`` is one :func:`arm_build_members` result per arm (None for
    an arm to skip). Returns the schema dict WITHOUT ``scores``.
    """
    species, league = state['species'], state['league']
    forms = pool_forms(state)
    if not forms:
        return None
    focal_shadow = bool(state['shadow'])
    focal_moveset = forms[0][2]
    focal_name = forms[0][1]
    members, index = [], {}
    ranks = {}

    def add(shadow, ivs, name, moveset):
        key = (bool(shadow), tuple(int(v) for v in ivs))
        if key not in index:
            if shadow not in ranks:
                ranks[shadow] = {(e['atk_iv'], e['def_iv'], e['sta_iv']):
                                 e['rank'] for e in
                                 iv_rank(species, league=league,
                                         shadow=shadow)}
            index[key] = len(members)
            members.append(_member(species, shadow, key[1], league, name,
                                   moveset, ranks[shadow].get(key[1])))
        return index[key]

    rank_cols = []
    for sh, nm, ms in forms:
        top = iv_rank(species, league=league, shadow=sh)[:n_rank]
        rank_cols.append([add(sh, (e['atk_iv'], e['def_iv'], e['sta_iv']),
                              nm, ms) for e in top])
    arms = []
    for arm, ab in enumerate(arm_builds):
        if ab is None:
            arms.append(None)
            continue
        meta = np.asarray(state['moveset_data'][arm]['meta'], dtype=float)
        tags = {}

        def tag(mi, t):
            tags.setdefault(mi, [])
            if t not in tags[mi]:
                tags[mi].append(t)
        for col in rank_cols:
            for mi in col:
                tag(mi, 'pvpoke_rank')
        sp1 = add(focal_shadow, meta[ab['sp1'], :3], focal_name,
                  focal_moveset)
        tag(sp1, 'sp1')
        blds = {}
        for key, roles in ab['builds'].items():
            blds[key] = {}
            for role, idx in roles.items():
                mi = add(focal_shadow, meta[idx, :3], focal_name,
                         focal_moveset)
                tag(mi, f'build:{role}')
                blds[key][role] = mi
        cols = sorted(tags)
        arms.append({'members': cols, 'tags': [tags[m] for m in cols],
                     'builds': blds, 'sp1': sp1,
                     'rank1': rank_cols[0][0]})
    pop = {'version': SCHEMA_VERSION, 'n_rank': int(n_rank), 'level': LEVEL,
           'render_mode': render_mode(state), 'members': members,
           'arms': arms}
    check_guards(pop)
    return pop


class PopulationGuardError(ValueError):
    """The population is missing a member it must carry."""


def check_guards(pop):
    """Every swept arm's columns carry SP1 and the focal form's rank-list #1.

    The two anchors every sentence the page prints is read against: SP1 is
    what a reader builds by default, and the rank list's #1 is PvPoke's
    headline spread. A population missing either is not the population the
    decision record specifies, so this raises rather than degrading.
    """
    for arm, a in enumerate(pop['arms']):
        if a is None:
            continue
        cols = a['members']
        for what in ('sp1', 'rank1'):
            if a.get(what) not in cols:
                raise PopulationGuardError(
                    f"mirror population arm {arm}: {what} is not a column")
        r1 = pop['members'][a['rank1']]
        if r1['rank'] != 1 or 'pvpoke_rank' not in a['tags'][
                cols.index(a['rank1'])]:
            raise PopulationGuardError(
                f"mirror population arm {arm}: rank-list #1 is not tagged")
        if 'sp1' not in a['tags'][cols.index(a['sp1'])]:
            raise PopulationGuardError(
                f"mirror population arm {arm}: SP1 is not tagged")
        for key, roles in a['builds'].items():
            for role, mi in roles.items():
                if mi not in cols:
                    raise PopulationGuardError(
                        f"mirror population arm {arm}: build {key}/{role} "
                        f"is not a column")


def _rank_members(state, n_rank):
    """The members :func:`select_population` adds first, in its order: the
    top ``n_rank`` of PvPoke's rank list per pool form ([] without forms)."""
    species, league = state['species'], state['league']
    return [_member(species, sh, (e['atk_iv'], e['def_iv'], e['sta_iv']),
                    league, nm, ms, e['rank'])
            for sh, nm, ms in pool_forms(state)
            for e in iv_rank(species, league=league, shadow=sh)[:n_rank]]


def _col_key(m):
    """What a member's column is swept with."""
    return (m['name'], m['fast'], list(m['charged']), m['ivs'])


def bake(state, movesets, bait_modes, sweep_batch_fn, sweep_kwargs,
         n_rank=N_RANK, on_select=None):
    """Choose the population and sweep every arm against it.

    ``movesets`` is ``[(fast, charged)]`` parallel to ``moveset_data``;
    ``bait_modes`` maps a bait tag ('bait' / 'nobait') to the composite mode
    string each sweep is run with. ``sweep_batch_fn`` (``iv_sweep_batch``)
    takes a list of ``iv_sweep`` keyword dicts and a ``take`` function and
    returns ``take`` of each result in order; every (arm, bait) sweep goes
    in one batch. ``on_select``, when given, is called with no argument
    once the population is chosen, before the sweeps of the columns that
    depend on it start (the rank columns may be running). Returns the
    schema dict, or None when the focal form has no moveset to sim.
    """
    import sweep_cache
    from deep_dive_lib import sweep
    t0 = time.time()
    n_sc = len(state['shield_scenarios'])

    def take(r):
        return r[2]

    def arm_calls(arm, cols):
        fast, charged = movesets[arm]
        return [dict(
            species=state['species'], fast_id=fast, charged_ids=charged,
            league=state['league'], shadow=state['shadow'],
            opponents=[c['name'] for c in cols],
            opp_movesets=[(c['fast'], c['charged']) for c in cols],
            shield_scenarios=state['shield_scenarios'],
            opp_iv_mode=mode,
            opp_ivs=[c['ivs'] for c in cols], want_results=False,
            **sweep_kwargs) for mode in bait_modes.values()]

    # The rank-list columns (select_population's first members, the same
    # for every arm) do not depend on the arms' builds: they are swept on
    # the pool while the builds are computed, and each arm's other columns
    # are queued behind them once the population is chosen. A sweep's
    # columns are independent, so the two parts, concatenated in column
    # order, are the columns one sweep over all of them gives.
    rank = (_rank_members(state, n_rank)
            if sweep_batch_fn is sweep.iv_sweep_batch else [])
    n_r = len(rank)
    rank_calls = [kw for arm in range(len(movesets))
                  for kw in arm_calls(arm, rank)] if rank else []
    queued = []                 # (arm, first extra call's index)

    def choose():
        arm_builds = _all_arm_builds(state)
        pop = select_population(state, arm_builds, n_rank=n_rank)
        t_sel = time.time() - t0
        extra = None
        if pop is not None and rank:
            members = pop['members']
            assert [_col_key(m) for m in members[:n_r]] == [
                _col_key(m) for m in rank], 'rank columns are not the prefix'
            extra, at = [], len(rank_calls)
            for arm, a in enumerate(pop['arms']):
                if a is None or len(a['members']) == n_r:
                    continue
                assert a['members'][:n_r] == list(range(n_r))
                queued.append((arm, at + len(extra)))
                extra += arm_calls(arm, [members[m]
                                         for m in a['members'][n_r:]])
            if sweep.extend_background(extra, [take] * len(extra)):
                extra = None
        # Once the population is chosen and before the sweeps that remain
        # run: on the background stream (rank columns) its tasks go ahead
        # of the queued chunks; otherwise ahead of the sweeps below.
        if pop is not None and on_select is not None:
            on_select()
        return pop, t_sel, extra

    if rank_calls:
        (pop, t_sel, extra), outs = sweep.background_sweeps(
            rank_calls, [take] * len(rank_calls), choose)
        if extra:
            # No background stream (fork start method): sweep them now.
            outs = list(outs) + list(sweep_batch_fn(extra, take=take))
    else:
        pop, t_sel, _ = choose()
        outs = []
    if pop is None:
        return None
    members = pop['members']
    if not rank:
        calls = [kw for arm, a in enumerate(pop['arms']) if a is not None
                 for kw in arm_calls(arm, [members[m] for m in a['members']])]
        outs = sweep_batch_fn(calls, take=take)
    extra_at = dict(queued)
    n_cols = 0
    k = 0
    for arm, a in enumerate(pop['arms']):
        if a is None:
            continue
        n_c = len(a['members'])
        n_iv = len(state['moveset_data'][arm]['meta'])
        a['scores'] = {}
        for b, tag in enumerate(bait_modes):
            if rank:
                parts = [outs[arm * len(bait_modes) + b]]
                if arm in extra_at:
                    parts.append(outs[extra_at[arm] + b])
            else:
                parts = [outs[k]]
                k += 1
            a['scores'][tag] = np.concatenate(
                [np.asarray(cs, dtype=np.int16).reshape(n_iv, n_sc, -1)
                 for cs in parts], axis=2)
            assert a['scores'][tag].shape[2] == n_c
            n_cols += n_c
    pop['bait_modes'] = dict(bait_modes)
    pop['engine_hash'] = sweep_cache.engine_hash()
    pop['gamemaster_hash'] = sweep_cache.gamemaster_hash()
    n_arm = sum(1 for a in pop['arms'] if a is not None)
    logger.info(f"  Mirror population: {len(members)} members, "
                f"{n_cols} column-sweeps over {n_arm} moveset(s) in "
                f"{time.time() - t0:.1f}s (selection {t_sel:.1f}s)")
    return pop
