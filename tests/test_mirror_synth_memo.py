"""synthesize_mirror_tier through the per-pass memo.

Moveset 0's narrative and its analysis sections both synthesize the mirror
tier from the same grid, anchors and stat lists; ``render._memo_mirror_tier``
keeps the result in the pass memo they already share
(``render._pass_memo_get``), so the second call computes nothing (pre-memo:
two calls of ``synthesize_mirror_tier`` per pass). This file pins that the
memoized tier equals the direct one, that each caller gets its own copy,
and that a change in any input it reads (the existing tiers' names, the
anchors, the shadow flag) is recomputed.
"""
from tests.conftest import load_deep_dive
from tests.test_mirror_synth import _anchor, _synth_inputs

load_deep_dive()                              # scripts/ on sys.path
from deep_dive_lib import render              # noqa: E402


def _call(memo, kw, anchors, tiers, shadow=True):
    return render._memo_mirror_tier(
        memo, 'Sableye', kw['scores_flat'], kw['nIvs'], kw['nS'], kw['nO'],
        kw['data_obj'], kw['scenarios'], kw['opponents'], anchors, tiers,
        shadow)


def _counting(monkeypatch):
    calls = []
    real = render._synthesize_mirror_tier

    def counting(**k):
        calls.append(k)
        return real(**k)
    monkeypatch.setattr(render, '_synthesize_mirror_tier', counting)
    return calls


def test_second_call_in_a_pass_is_served_from_the_memo(monkeypatch):
    calls = _counting(monkeypatch)
    kw = _synth_inputs()
    anchors = [_anchor('Sableye (Shadow)')]
    direct = _call(None, kw, anchors, [])
    assert direct and direct['name'] == 'Sableye (Shadow) Mirror Bulk'
    memo = {}
    a = _call(memo, kw, anchors, [{'name': 'General'}])
    b = _call(memo, kw, anchors, [{'name': 'General'}])
    assert a == b == direct
    assert len(calls) == 2                    # the direct call + one memo fill
    a['name'] = 'changed'                     # callers own their copy
    assert _call(memo, kw, anchors, [{'name': 'General'}]) == direct
    assert len(calls) == 2


def test_inputs_it_reads_are_part_of_the_key(monkeypatch):
    calls = _counting(monkeypatch)
    kw = _synth_inputs()
    anchors = [_anchor('Sableye (Shadow)')]
    memo = {}
    assert _call(memo, kw, anchors, [])
    # an existing tier that names the mirror: the synth bails
    assert _call(memo, kw, anchors,
                 [{'name': 'Sableye (Shadow) Mirror Bulk'}]) is None
    # other anchors (a new list): recomputed, the plain entry only -> bail
    assert _call(memo, kw, [_anchor('Sableye')], []) is None
    # the shadow flag: the plain column loses everywhere -> no tier
    assert _call(memo, kw, anchors, [], shadow=False) is None
    assert len(calls) == 4
