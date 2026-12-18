"""A quad's four preps share their policy-free steps with the disk cache on.

With the sweep cache on, ``_sweep_prepare_twin`` and ``_quad_pair`` each ran
a full ``_sweep_prepare``, so a quad (PvPoke bait / no-bait plus the two
strat-tier twins) built the opponent stats, IV metadata, profiles and every
missing opponent's signature groups four times. None of those read the bait
or policy axis, so the twins now reuse the first prep's (``_base``) and redo
only the cache lookup on. Differential: the batch's values equal four
unshared sweeps, and the signature groups are built once per opponent.
"""
import pytest

from tests.conftest import load_deep_dive

load_deep_dive()                     # puts scripts/ on sys.path
from deep_dive_lib import sweep as S     # noqa: E402
import deep_dive_signature as sig        # noqa: E402
import sweep_cache                       # noqa: E402

from tests.test_sweep_tier_quad import (  # noqa: E402
    CASES, _calls, _check_equal, _quad_formed)


@pytest.fixture(autouse=True)
def _workers_read_the_pinned_cache(monkeypatch):
    monkeypatch.setenv('GOPVPSIM_PIN_DATA_CACHE', '1')


def test_cache_on_quad_builds_signature_groups_once(tmp_path, monkeypatch):
    """Azumarill GL, 4 opponents, cache on and cold (a tmp root, never the
    real cache): the quad forms, its values equal four unshared sweeps, and
    signature_groups runs once per opponent. Pre-change (MEASURED): 16
    calls, 4 per opponent (one per prep)."""
    focal = 'Azumarill'
    want = [S.iv_sweep(**kw) for kw in _calls(focal)]
    calls = _calls(focal, cache=True)
    n_calls = [0]
    real = sig.signature_groups

    def counted(*a, **kw):
        n_calls[0] += 1
        return real(*a, **kw)

    monkeypatch.setattr(sig, 'signature_groups', counted)
    monkeypatch.setattr(sweep_cache, 'CACHE_DIR', tmp_path / 'quad')
    got = S.iv_sweep_batch(calls)
    _quad_formed(got)
    _check_equal(got, want, (focal, 'quad, cache cold, shared prep'))
    n_opps = len(CASES[focal][0])
    assert 1 <= n_calls[0] <= n_opps, n_calls[0]
