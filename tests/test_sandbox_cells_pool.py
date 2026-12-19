"""The sandbox builder's re-sims on the dive's pool, and the split verifier.

``sandbox_cells.build`` re-sims its candidate cells on the dive's
long-lived worker pool when one is alive (and there are at least
``POOL_MIN_CELLS``), and ``pvpoke_sandbox.verify_urls(processes=n)`` splits
its URLs over several node processes. Both are pure reshufflings of the
same work: this file pins that the payload, and every URL and battle
handed to the verifier, equal the serial in-parent build's, in the same
order.

The pool half fakes the verifier (as tests/test_strat_sandbox_literal.py
does); the node half needs node + ../pvpoke and skips without them.
"""
import copy
import json
import shutil
from pathlib import Path

import pytest

from tests.conftest import load_deep_dive

dd = load_deep_dive()                         # scripts/ on sys.path
import pvpoke_sandbox as S                    # noqa: E402
from deep_dive_lib import sandbox_cells as X  # noqa: E402
from deep_dive_lib import sweep               # noqa: E402

_PVPOKE = Path(__file__).resolve().parents[2] / 'pvpoke'


def _build(state, monkeypatch):
    seen = []

    def verify(urls, **_k):
        start = len(seen)
        seen.extend([u] for u in urls)
        return [{'i': start + j} for j in range(len(urls))]

    def mismatches(rep, result, s0, s1):
        seen[rep['i']] += [result.pvpoke_score(0), result.pvpoke_score(1),
                           list(result.hp_remaining),
                           list(result.energy_remaining),
                           (s0.atk_stage, s0.def_stage),
                           (s1.atk_stage, s1.def_stage)]
        return []

    monkeypatch.setattr(S, 'verify_urls', verify)
    monkeypatch.setattr(S, 'replay_mismatches', mismatches)
    st = copy.deepcopy(state)
    out = X.build(st, [dd.sp_rank_array(md['meta'])
                       for md in st['moveset_data']], commit='test')
    return json.dumps(out), seen


def test_pool_build_equals_the_serial_build(both_tier_axes_state,
                                            monkeypatch):
    sweep._discard_shared_pool()
    serial, seen_serial = _build(both_tier_axes_state, monkeypatch)
    sweep._ensure_shared_pool(2)
    calls = []
    real = sweep.pool_imap_unordered

    def counting(*a, **k):
        calls.append(a[3])
        return real(*a, **k)

    monkeypatch.setattr(sweep, 'pool_imap_unordered', counting)
    try:
        pooled, seen_pooled = _build(both_tier_axes_state, monkeypatch)
    finally:
        sweep._discard_shared_pool()
    # The pooled build really ran on the pool, on a non-trivial build.
    assert calls == [X._cells_task]
    assert len(seen_serial) >= X.POOL_MIN_CELLS
    assert pooled == serial
    assert seen_pooled == seen_serial


@pytest.mark.local_artifacts
def test_split_verify_equals_one_batch(both_tier_axes_state, monkeypatch):
    if not (_PVPOKE / 'src' / 'data' / 'gamemaster.json').exists():
        pytest.skip('../pvpoke checkout not present')
    if shutil.which('node') is None:
        pytest.skip('node not on PATH')
    sweep._discard_shared_pool()
    real_verify = S.verify_urls
    _payload, seen = _build(both_tier_axes_state, monkeypatch)
    urls = [s[0] for s in seen][:120]
    one = real_verify(urls)
    monkeypatch.setattr(S, 'VERIFY_MIN_BATCH', 25)
    split = real_verify(urls, processes=4)
    assert len(one) == len(urls) and all('score' in r for r in one)
    assert split == one


def test_worker_init_carries_the_moveset_variant_registry(monkeypatch):
    """A pool worker resolves a moveset-variant opponent by its base
    species. The variant registry is process-local, so ``_cells_init``
    has to bring it. Pre-fix (2026-12-19) it did not, and the first dive
    of the bake, Swalot in the EUIC cup (pool line ``Swalot | fast=MUD_SHOT
    | charged=SLUDGE,ICE_BEAM``), died in ``_Builder.opp`` with
    "No defaultIVs['cp1500'] for 'Swalot (Mud Shot / Sludge+Ice Beam)'"."""
    from deep_dive_lib import opponents as O
    name = 'Swalot (Mud Shot / Sludge+Ice Beam)'
    slim = {'species': 'Swalot', 'league': 'great', 'shadow': False,
            'opponent_names': [name],
            'opp_movesets': [('MUD_SHOT', ['SLUDGE', 'ICE_BEAM'])],
            'shield_scenarios': [(1, 1)], 'moveset_data': []}
    monkeypatch.setattr(O, '_OPPONENT_VARIANT_REGISTRY', {})   # a new worker
    monkeypatch.setattr(X, '_worker_builder', {})
    # The failure the registry prevents (the control for this test).
    with pytest.raises(ValueError, match='No defaultIVs'):
        X._Builder(slim).opp(0, 'pvpoke')
    X._cells_init(slim, {name: ('Swalot', False)})
    side, spec = X._worker_builder['b'].opp(0, 'pvpoke')
    assert side[0] == 'Swalot'
    assert spec.fast == 'MUD_SHOT' and spec.charged == ['SLUDGE', 'ICE_BEAM']
