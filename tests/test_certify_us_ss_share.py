"""cramorant_certify._sim_unit: SS cells copied from US under the tier probe.

With configs ('US', 'SS') the worker sims each US cell under
battle._TIER_PROBE watching the focal seat, and copies the US score into
SS wherever the probe stays quiet. With the configs in the other order
('SS', 'US') nothing is shared: every cell of both configs is simmed. The
two orders must give identical arrays and the same returned cell count,
the shared order must call sim_cell fewer times, and the opponents below
must part US from SS on some cells (so the re-sim path is exercised, not
only the copy).

Pre-change value: the shared order called sim_cell 108 times per task
here, the same as the unshared order (3 IVs x 2 caps x 9 scenarios x 2
configs).
"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

import cramorant_certify as CC  # noqa: E402
from gopvpsim.data import get_default_moveset  # noqa: E402

IVS = [(0, 0, 0), (15, 15, 15), (5, 10, 15)]


@pytest.mark.parametrize('opp', ['Registeel', 'Lapras', 'Feraligatr',
                                 'Cramorant'])
@pytest.mark.parametrize('bait', ['bait', 'nobait'])
def test_shared_us_ss_equals_unshared(opp, bait, monkeypatch):
    fast, charged = get_default_moveset('cramorant', 'ultra')
    ofast, ocharged = get_default_moveset(opp, 'ultra')
    spec = (opp, False, ofast, list(ocharged), (15, 15, 15))

    real = CC.sim_cell
    calls = [0]

    def counting(*a, **kw):
        calls[0] += 1
        return real(*a, **kw)

    monkeypatch.setattr(CC, 'sim_cell', counting)

    def run(configs):
        calls[0] = 0
        _, out, n = CC._sim_unit(((0, 0), 'ultra', fast, list(charged), IVS,
                                  spec, bait, configs))
        return out, n, calls[0]

    shared, n_cells_shared, n_shared = run(('US', 'SS'))
    plain, n_cells_plain, n_plain = run(('SS', 'US'))
    assert n_cells_shared == n_cells_plain == n_plain
    for c in ('US', 'SS'):
        assert shared[c].shape == (len(CC.CAPS), len(IVS), 9)
        np.testing.assert_array_equal(shared[c], plain[c])
    # Non-trivial: real scores, not an all-zero array.
    assert shared['US'].max() > 0
    assert n_plain == 2 * len(CC.CAPS) * len(IVS) * 9
    assert n_shared < n_plain
    if opp == 'Cramorant':
        # Mirror exemption: no sheet, so every SS cell is a copy.
        assert n_shared == n_plain // 2
        np.testing.assert_array_equal(shared['US'], shared['SS'])
    else:
        # Some cells part the tiers: the re-sim path ran.
        assert n_shared > n_plain // 2
        assert (shared['US'] != shared['SS']).any()
