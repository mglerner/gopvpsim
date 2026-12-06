"""Machine probes (power, lid, memory, disk, the bake's processes); a failed probe reads as None."""
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import config


_PROBES = [0.0, None]
PROBE_KEYS = {"ac": None, "lid_closed": None, "mem_free_pct": None, "disk_free_gb": None, "cache_age_h": None,
              "chain_proc": None, "load": None, "cores": None, "batt_pct": None, "workers_mb": None, "sprite_stubs": None}
WORKER_CMDS = ("deep_dive.py", "deep_dive_slayer.py", "run_website_dives.py", "run_iv_guides.py")


def _sh(cmd, timeout=3):
    """(rc, stdout); (None, '') when the command cannot run (missing, blocked, timeout)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, ""


def run_probes(root, cache_dir=config.CACHE_DIR):
    """Machine state; any probe that fails reads as None (unknown), never as bad."""
    now = time.time()
    if _PROBES[1] is not None and now - _PROBES[0] < config.PROBE_TTL:
        return _PROBES[1]
    out = dict(PROBE_KEYS)
    rc, txt = _sh(["pmset", "-g", "batt"])
    if rc == 0:
        out["ac"] = True if "AC Power" in txt else False if "Battery Power" in txt else None
        m = re.search(r"(\d+)%", txt)
        out["batt_pct"] = int(m[1]) if m else None
    try:
        out["load"] = os.getloadavg()
    except OSError:
        pass
    out["cores"] = os.cpu_count()
    out["workers_mb"] = worker_mem_mb()
    rc, txt = _sh(["ioreg", "-r", "-k", "AppleClamshellState", "-d", "4"])
    if rc == 0:
        m = re.search(r'"AppleClamshellState" = (Yes|No)', txt)
        out["lid_closed"] = (m[1] == "Yes") if m else None
    rc, txt = _sh(["memory_pressure", "-Q"])
    if rc == 0:
        m = re.search(r"free percentage: (\d+)%", txt)
        out["mem_free_pct"] = int(m[1]) if m else None
    try:
        out["disk_free_gb"] = shutil.disk_usage(root).free / 1e9
    except OSError:
        pass
    try:
        ages = [p.stat().st_mtime for p in Path(cache_dir).glob("*.json")]
        out["cache_age_h"] = (now - min(ages)) / 3600 if ages else None
    except OSError:
        pass
    try:                                             # stub PNGs in the sprite cache (the dive pages embed them)
        out["sprite_stubs"] = sorted(str(p) for p in config.SPRITE_DIR.glob("*.png") if p.stat().st_size < config.SPRITE_STUB_B)
    except OSError:
        pass
    # pgrep: rc 0 = found, rc 1 = the list was read and nothing matched; anything else (rc 3
    # "Cannot get process list" in the sandbox, PermissionError) = unknown.
    rc, txt = _sh(["pgrep", "-f", "overnight_redive.sh"])
    out["chain_proc"] = True if rc == 0 and txt.strip() else False if rc == 1 else None
    _PROBES[:] = [now, out]
    return out


def worker_mem_mb(ps_text=None):
    """Resident memory (MB) of the bake's processes: every process under one whose command runs
    a dive or an IV guide (the multiprocessing workers have anonymous commands, so the tree is
    followed). None when ps is not permitted (the sandbox) or nothing matches."""
    if ps_text is None:
        rc, ps_text = _sh(["ps", "-axo", "pid=,ppid=,rss=,command="])
        if rc != 0:
            return None
    procs, kids = {}, {}
    for line in ps_text.splitlines():
        parts = line.split(None, 3)
        if len(parts) < 3 or not parts[0].isdigit() or not parts[1].isdigit() or not parts[2].isdigit():
            continue
        pid, ppid, rss = int(parts[0]), int(parts[1]), int(parts[2])
        procs[pid] = (rss, parts[3] if len(parts) > 3 else "")
        kids.setdefault(ppid, []).append(pid)
    roots = [pid for pid, (_, cmd) in procs.items() if any(k in cmd for k in WORKER_CMDS)]
    if not roots:
        return None
    seen, todo = set(), list(roots)
    while todo:
        pid = todo.pop()
        if pid not in seen:
            seen.add(pid)
            todo += kids.get(pid, [])
    return sum(procs[p][0] for p in seen if p in procs) / 1024
