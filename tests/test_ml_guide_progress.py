"""ML IV-guide progress reporting: iv_envelope_analysis routes progress through
the structured logger (no bare print), and the two watch views surface each
running worker's current phase from its per-guide log.

These are FAST source/helper tests — they never run iv_envelope_analysis or any
battle sim (which would collide on output files and be slow). The phase-line
logic is exercised by calling the watch-view helpers directly against synthetic
per-guide / wrapper logs.
"""
import ast
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import iv_guides_status as igs  # noqa: E402
import chain_status as cs  # noqa: E402

ANALYSIS = REPO_ROOT / "scripts" / "iv_envelope_analysis.py"


def _print_calls(src):
    """Line numbers of real ``print(...)`` / ``builtins.print(...)`` CALLS.

    AST, not a substring scan (the tokenize/AST idiom of
    tests/test_win_boundary.py's ``>=`` scan). The old ``"print(" not in src``
    pin was both too broad and too narrow: a COMMENT reading "never call
    print() here" failed it, while ``print (x)`` and ``builtins.print(x)``
    slipped past. Structure excludes comments and docstrings and sees through
    the space, and ``pprint(``/``sprint(`` are simply different names.
    """
    lines = []
    for node in ast.walk(ast.parse(src)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id == "print":
            lines.append(node.lineno)
        elif (isinstance(func, ast.Attribute) and func.attr == "print"
              and isinstance(func.value, ast.Name)
              and func.value.id == "builtins"):
            lines.append(node.lineno)
    return sorted(lines)


def _calls_to_logger(src):
    """Line numbers of ``<something>.logger.<level>(...)`` / ``logger.<level>(...)``
    calls -- the routing the guard below says progress must use."""
    return sorted(
        node.lineno
        for node in ast.walk(ast.parse(src))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "logger")


def test_no_bare_print_in_iv_envelope():
    """All progress/status is routed through the structured logger."""
    src = ANALYSIS.read_text()
    # Anti-vacuity: an empty or truncated file has no print() calls either, so
    # assert the positive half of the contract before asserting the negative.
    assert _calls_to_logger(src), (
        f"{ANALYSIS.name} has no logger calls -- empty, truncated, or moved?")
    offenders = _print_calls(src)
    assert not offenders, (
        "iv_envelope_analysis.py must route progress through the logger, "
        f"not bare print() -- calls at lines {offenders}")


def test_print_scanner_sees_the_shapes_the_old_substring_pin_did_not():
    """Scanner self-test: without it, a scan that stopped matching would leave
    the guard above green forever (the anti-vacuity companion pattern of
    tests/test_win_boundary.py's test_emitted_scan_finds_code_but_not_comments
    through test_emitters_are_actually_covered_by_the_emitted_scan)."""
    src = (
        "# never call print() here\n"                 # 1: comment, not a call
        "'''docstring naming print(x)'''\n"           # 2: string, not a call
        "import builtins\n"                           # 3
        "def f(x):\n"                                 # 4
        "    pprint(x)\n"                             # 5: different name
        "    sprint(x)\n"                             # 6: different name
        "    print(x)\n"                              # 7: CALL
        "    print (x)\n"                             # 8: CALL (space)
        "    builtins.print(x)\n"                     # 9: CALL (qualified)
    )
    assert _print_calls(src) == [7, 8, 9]


def test_species_from_cmd_reconstructs_full_name():
    """Both watch views recover a spaced/paren'd species (and skip flags) so the
    slug -> per-guide-log mapping resolves the path the worker wrote."""
    cmd = ("/usr/bin/python scripts/iv_envelope_analysis.py --all-shields "
           "--iv-floor 10 Dialga (Origin)")
    assert igs._species_from_cmd(cmd) == "Dialga (Origin)"
    assert cs._ml_species_from_cmd(cmd) == "Dialga (Origin)"


def test_species_from_cmd_skips_the_policy_flag():
    """A strat guide's worker carries '--policy pogodives'. Pre-fix both views
    returned '--policy pogodives Dialga (Origin)' and the phase lookup read
    userdata/logs/iv_guides/--policy_pogodives_dialga_origin.log."""
    for play in ("pvpoke", "pogodives"):
        cmd = ("/usr/bin/python scripts/iv_envelope_analysis.py --all-shields "
               f"--policy {play} Dialga (Origin)")
        assert igs._species_from_cmd(cmd) == "Dialga (Origin)"
        assert cs._ml_species_from_cmd(cmd) == "Dialga (Origin)"
        assert cs._ml_slug(cs._ml_species_from_cmd(cmd)) == "dialga_origin"


def test_slug_matches_iv_envelope_formula():
    for slugger in (igs._slug, cs._ml_slug):
        assert slugger("Dialga (Origin)") == "dialga_origin"


_SYNTH_LOG = (
    "[2026-06-27 18:18:49.274] RESULT  deep_dive: Dialga (Origin): 3 opponents\n"
    "[2026-06-27 18:18:53.387] INFO    deep_dive: [hundo 4/4] wbb_vs_bb: 2 won (of 9)\n"
    "[2026-06-27 18:18:53.388] INFO    deep_dive: [recommended 32/64] combos\n"
)
_EXPECTED_PHASE = "[recommended 32/64] combos"


def test_iv_guides_status_worker_phase(monkeypatch, tmp_path):
    """worker_phase reads the per-guide log (cwd-relative) and strips the
    structured-logger prefix, surfacing the last phase line."""
    monkeypatch.chdir(tmp_path)
    log = tmp_path / "userdata" / "logs" / "iv_guides" / "dialga_origin.log"
    log.parent.mkdir(parents=True)
    log.write_text(_SYNTH_LOG)
    assert igs.worker_phase("Dialga (Origin)") == _EXPECTED_PHASE
    # Missing log (worker just launched) is tolerated.
    assert igs.worker_phase("Nonexistent Mon") == ""


def test_chain_status_worker_phase(monkeypatch, tmp_path):
    """_ml_worker_phase reads the per-guide log under REPO_ROOT and strips the
    prefix, surfacing the last phase line; missing log -> ''."""
    monkeypatch.setattr(cs, "REPO_ROOT", tmp_path)
    log = tmp_path / "userdata" / "logs" / "iv_guides" / "dialga_origin.log"
    log.parent.mkdir(parents=True)
    log.write_text(_SYNTH_LOG)
    assert cs._ml_worker_phase("Dialga (Origin)") == _EXPECTED_PHASE
    assert cs._ml_worker_phase("Nonexistent Mon") == ""


def test_print_ml_guides_parses_synthetic_wrapper(capsys, tmp_path, monkeypatch):
    """print_ml_guides digests a synthetic batch/wrapper log without crashing
    and reflects the parsed completion line."""
    # The live process table is not this test's subject (and a bake running
    # on the machine would change the output): no workers.
    monkeypatch.setattr(cs, "_ml_active_workers", lambda: [])
    wrapper = tmp_path / "overnight_20260627_181800.log"
    wrapper.write_text(
        "Detected 8 physical cores; reserving 1; running up to 7 concurrent dives.\n"
        "5 species to generate.\n"
        "[1/5] OK   Dialga (Origin) (2.0 min) dialga-origin-ml-iv-guide\n"
    )
    cs.print_ml_guides(wrapper, 100)
    out = capsys.readouterr().out
    assert "ML IV guides" in out
    assert "1/5" in out


@pytest.mark.parametrize("exc", [PermissionError(1, "Operation not permitted", "ps"),
                                 FileNotFoundError(2, "No such file", "ps")])
def test_ps_that_cannot_run_reads_as_no_workers(monkeypatch, exc):
    """A status view must survive a ps it cannot run. Pre-fix (2026-12-10):
    only FileNotFoundError was caught, so under a sandbox that forbids ps the
    PermissionError escaped and print_ml_guides crashed."""
    def boom(*a, **k):
        raise exc
    monkeypatch.setattr(cs.subprocess, "run", boom)
    assert cs._ml_active_workers() == []
    assert cs.pid_etime(1) is None
