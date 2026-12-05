"""The best-buddy pass with the disk sweep cache on: ``iv_sweep``'s
``base_max_level`` builds each missing L51 column from the cached L50 one.

An IV whose level is the same at both caps fights the same battles, so a
missing L51 column sims only the stat profiles holding an IV that moves and
takes every other cell from the same moveset's L50 column for that opponent
(deep_dive_lib.sweep._seed_from_base). The column it writes must be the one
a full L51 sweep writes -- the whole IV grid, same planes, dtypes and
sidecar -- and every return but ``n_sims`` must equal the full sweep's.

Differential against the full sweep, every cache in a scratch directory
under tmp_path (``sweep_cache.CACHE_DIR`` is the only place the sweep cache
reads or writes): cold, a partial hit (some L51 columns already cached),
warm, and the fallback when the L50 columns are not cached.
"""
import multiprocessing
import zipfile
from pathlib import Path

import pytest

from tests.conftest import REPO_ROOT, load_deep_dive

load_deep_dive()                # scripts/ on sys.path, deep_dive registered
import sweep_cache  # noqa: E402
from deep_dive_lib.sweep import compute_iv_metadata, iv_sweep  # noqa: E402
from gopvpsim.data import get_default_moveset  # noqa: E402
from gopvpsim.pokemon import bestbuddy_caps  # noqa: E402

# Azumarill in Great League: 53 of its 4096 IVs reach a higher level with
# best buddy, the rest are CP-capped below L50 and do not move.
SPECIES, LEAGUE = 'Azumarill', 'great'
# The last opponent repeats the second: the sweep's opponent dedup sims it
# once and copies the column, so that path is covered too.
OPPONENTS = ['Medicham', 'Registeel', 'Lickitung', 'Swampert', 'Registeel']
ALL9 = [(a, b) for a in (0, 1, 2) for b in (0, 1, 2)]
BASE_CAP, ALT_CAP = bestbuddy_caps(LEAGUE)


@pytest.fixture(autouse=True)
def _pinned_data(monkeypatch):
    # Serve the existing data cache whatever its age (no refetch mid-test).
    monkeypatch.setenv('GOPVPSIM_PIN_DATA_CACHE', '1')


def _sweep(cache_dir, monkeypatch, capture_energy, mode, **kw):
    monkeypatch.setattr(sweep_cache, 'CACHE_DIR', cache_dir)
    fast, charged = get_default_moveset(SPECIES, LEAGUE)
    _results, n, scores, meta, energy = iv_sweep(
        SPECIES, fast, charged, LEAGUE, False, OPPONENTS,
        [get_default_moveset(o, LEAGUE) for o in OPPONENTS], ALL9,
        opp_iv_mode=mode, use_sweep_cache=True,
        capture_energy=capture_energy,
        reserve_cpus=max(0, multiprocessing.cpu_count() - 4), **kw)
    return n, (scores, meta, energy)


def _base(cache_dir, monkeypatch, capture_energy, mode):
    return _sweep(cache_dir, monkeypatch, capture_energy, mode)


def _alt(cache_dir, monkeypatch, capture_energy, mode, seeded):
    kw = {'base_max_level': BASE_CAP} if seeded else {}
    return _sweep(cache_dir, monkeypatch, capture_energy, mode,
                  focal_max_level=ALT_CAP, **kw)


def _alt_dir(root):
    """The one focal directory holding L51 columns under ``root``."""
    import json
    dirs = [d for d in root.iterdir()
            if json.loads((d / 'meta.json').read_text())['focal_max_level']
            == ALT_CAP]
    assert len(dirs) == 1, dirs
    return dirs[0]


def _snapshot(root):
    """Every file under ``root``: the decoded bytes of each .npz member (the
    serialized arrays, header included; the zip's own timestamps excluded),
    the text of every other file."""
    out = {}
    for p in sorted(root.rglob('*')):
        if p.is_dir():
            continue
        rel = str(p.relative_to(root))
        if p.suffix == '.npz':
            with zipfile.ZipFile(p) as z:
                out[rel] = [(n, z.read(n)) for n in z.namelist()]
        else:
            out[rel] = p.read_text()
    return out


@pytest.mark.slow
# The second case also covers a composite mode (rank-1 opponent IVs, no
# bait, an energy lead), whose axes are all in the focal key.
@pytest.mark.parametrize('capture_energy,mode', [
    (False, 'pvpoke'), (True, 'rank1:nobait:e1')])
def test_seeded_alt_sweep_equals_full_sweep(tmp_path, monkeypatch,
                                            capture_energy, mode):
    # Non-triviality: some but not all IVs move between the caps.
    m50 = compute_iv_metadata(SPECIES, LEAGUE, focal_max_level=BASE_CAP)
    m51 = compute_iv_metadata(SPECIES, LEAGUE, focal_max_level=ALT_CAP)
    moved = [i for i, (a, b) in enumerate(zip(m50, m51))
             if a['level'] != b['level']]
    assert 0 < len(moved) < len(m51)

    # 1. Reference: L50 then the full L51 sweep, cache in A.
    a = tmp_path / 'A'
    _n50, ref50 = _base(a, monkeypatch, capture_energy, mode)
    n_full, ref = _alt(a, monkeypatch, capture_energy, mode, seeded=False)
    snap_a = _snapshot(a)
    assert any(k.endswith('.npz') for k in snap_a)
    # A "copy every row from L50" bug must fail: some moved IV scores
    # differently at L51.
    blk = len(ALL9) * len(OPPONENTS)
    assert any(ref50[0][i * blk:(i + 1) * blk] != ref[0][i * blk:(i + 1) * blk]
               for i in moved)
    assert (ref[2] is not None) == capture_energy

    # 2. New path, cold, in B: same returns, same cache, fewer sims.
    b = tmp_path / 'B'
    _base(b, monkeypatch, capture_energy, mode)
    n_cold, got = _alt(b, monkeypatch, capture_energy, mode, seeded=True)
    assert got == ref
    assert _snapshot(b) == snap_a
    assert 0 < n_cold < n_full, (n_cold, n_full)

    # 3. Partial hit, in C: the L50 columns plus SOME L51 columns from the
    # full sweep. Those are served as they are (not rewritten: same inode),
    # the rest are built from the L50 columns.
    c = tmp_path / 'C'
    _base(c, monkeypatch, capture_energy, mode)
    alt_a = _alt_dir(a)
    cols = sorted(p.stem for p in alt_a.glob('*.npz'))
    assert len(cols) == 4      # 5 opponents, the repeated one shares a key
    keep = cols[:2]
    alt_c = c / alt_a.name
    alt_c.mkdir()
    (alt_c / 'meta.json').write_text((alt_a / 'meta.json').read_text())
    for stem in keep:
        for ext in ('.npz', '.json'):
            (alt_c / (stem + ext)).write_bytes(
                (alt_a / (stem + ext)).read_bytes())
    inodes = {stem: (alt_c / (stem + '.npz')).stat().st_ino for stem in keep}
    n_part, got = _alt(c, monkeypatch, capture_energy, mode, seeded=True)
    assert got == ref
    assert _snapshot(c) == snap_a
    assert {s: (alt_c / (s + '.npz')).stat().st_ino for s in keep} == inodes
    assert 0 < n_part < n_cold, (n_part, n_cold)

    # 4. Warm, on B: every column hits, nothing is simmed.
    n_warm, got = _alt(b, monkeypatch, capture_energy, mode, seeded=True)
    assert got == ref
    assert n_warm == 0
    assert _snapshot(b) == snap_a

    # 5. Fallback, in D: no L50 columns cached -> the full sweep.
    d = tmp_path / 'D'
    n_fb, got = _alt(d, monkeypatch, capture_energy, mode, seeded=True)
    assert got == ref
    assert n_fb == n_full
    assert [p.name for p in d.iterdir()] == [alt_a.name]
    assert _snapshot(d / alt_a.name) == _snapshot(alt_a)


def test_cache_dir_is_the_scratch_dir(tmp_path, monkeypatch):
    """The isolation the test above relies on: SweepCache puts its columns
    under sweep_cache.CACHE_DIR as read at construction, and this module
    and deep_dive_lib.sweep share the one sweep_cache module."""
    import deep_dive_lib.sweep as sweep_mod
    monkeypatch.setattr(sweep_cache, 'CACHE_DIR', tmp_path)
    cache = sweep_cache.SweepCache({'species': 'X', 'league': 'great'})
    assert cache.dir.parent == tmp_path
    assert Path(sweep_mod.__file__).resolve().is_relative_to(REPO_ROOT)
    assert Path(sweep_cache.__file__).resolve().is_relative_to(REPO_ROOT)
