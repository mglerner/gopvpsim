"""publish_website.sh and overnight_redive.sh build what a publish needs.

2026-12-07: the first Meta Explorer bake ended with the publish gate red
(the chain re-rendered the Cramorant pages but never ran the post-bake
certification), and publish_website.sh rebuilt the index but not the Meta
Explorer page, so a change to the page's code needed a bake to ship.
"""
import os
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PUBLISH = (REPO / 'scripts' / 'publish_website.sh').read_text()
CHAIN = (REPO / 'scripts' / 'overnight_redive.sh').read_text()


def _code(src):
    return '\n'.join(ln for ln in src.splitlines() if not ln.lstrip().startswith('#'))


def test_publish_rebuilds_the_meta_explorer_before_the_index_and_gates():
    code = _code(PUBLISH)
    build = code.index('build_meta_report_page.py')
    assert '--out "${SRC}/meta"' in code and '--data-dir "${META_EXPORT}"' in code
    assert build < code.index('build_website_index.py') < code.index('run_ship_gates.py')
    # the hour-long export stays in the chain
    assert 'meta_export.py' not in code


def test_publish_lists_the_which_build_sidecars_and_ships_the_gzip_config():
    # The app fetches which_build/manifest.json, and JSON is only compressed
    # because the site carries its own .htaccess; the site tree is not in
    # git, so both must be (re)built by the publish itself, before the gates
    # and the rsync.
    code = _code(PUBLISH)
    man = code.index('which_build_export.py" --site "$SRC"')
    ht = code.index('cp "${REPO_ROOT}/scripts/website_htaccess" "${SRC}/.htaccess"')
    assert man < code.index('run_ship_gates.py') < code.index('rsync -avzh --delete')
    assert ht < code.index('rsync -avzh --delete')
    conf = (REPO / 'scripts' / 'website_htaccess').read_text()
    assert 'AddOutputFilterByType DEFLATE application/json' in conf
    # A type list in .htaccess REPLACES the host default: with json alone
    # (the first version, published 2026-12-30) HTML went out uncompressed,
    # a dive page at 20.9 MB.
    assert re.search(r'AddOutputFilterByType DEFLATE[^\n]*\btext/html\b', conf)
    assert '<IfModule mod_deflate.c>' in conf      # a host without it must not 500
    # the sidecars and the manifest are not among the publish excludes
    excl = re.search(r'RSYNC_EXCLUDES=\(([^)]*)\)', code).group(1)
    assert 'which_build' not in excl and 'htaccess' not in excl


def _cram_step():
    step = re.search(r'step "Rebuilding website index[^"]*" \\\n\s+bash -c "([^"]+)"',
                     _code(CHAIN))
    assert step, 'the index step no longer carries the certification'
    return step


def test_chain_certifies_cramorant_before_the_ship_gates():
    code = _code(CHAIN)
    step = _cram_step()
    cmds = [c.strip() for c in step.group(1).split('&&')]
    # PLAN2 C5: the US-artifact check comes first. Pre-C5 the step began
    # at the certifier (--out), which overwrote the record before anything
    # checked the artifacts' stride.
    assert [c.split()[1] for c in cmds] == [
        'scripts/cramorant_certify.py', 'scripts/cramorant_certify.py',
        'scripts/render_pogodives_strategy_article.py',
        'scripts/cramorant_certify.py', 'scripts/strat_grid.py',
        'scripts/render_strat_page.py', 'scripts/build_website_index.py']
    # the strategy page: fresh grids, then the site copy (--site refuses an
    # empty passage and verifies its example links)
    assert '--restart' in cmds[4] and cmds[5].split()[2:] == ['--site']
    assert cmds[0].split()[2:] == ['--check-artifact']
    assert '--out userdata/certify/cramorant_record.json' in cmds[1] and '--selftest' in cmds[1]
    assert '--check-record userdata/certify/cramorant_record.json' in cmds[3]
    assert step.start() < code.index('run_ship_gates.py')
    # the record path is the one the publish gate reads
    assert 'userdata/certify/cramorant_record.json' in PUBLISH


def _run_cram_step(tmp_path, failing):
    """Run the step's own bash -c string with a stub ``python`` on PATH
    that logs its arguments and exits 1 on a call containing ``failing``
    (None: every call passes). No real script runs."""
    stub = tmp_path / 'bin' / 'python'
    stub.parent.mkdir()
    log = tmp_path / 'calls.log'
    stub.write_text('#!/bin/sh\n'
                    f'echo "$*" >> {log}\n'
                    + (f'case "$*" in *{failing}*) exit 1;; esac\n' if failing else '')
                    + 'exit 0\n')
    stub.chmod(0o755)
    env = dict(os.environ, PATH=f'{stub.parent}:{os.environ["PATH"]}')
    rc = subprocess.run(['bash', '-c', _cram_step().group(1)], cwd=tmp_path,
                        env=env).returncode
    return rc, log.read_text().splitlines()


def test_chain_cramorant_step_stops_at_a_missing_artifact(tmp_path):
    rc, calls = _run_cram_step(tmp_path, '--check-artifact')
    # pre-C5 the first call was the certifier itself, writing the record
    assert rc != 0 and calls == ['scripts/cramorant_certify.py --check-artifact']
    (tmp_path / 'ok').mkdir()
    rc, calls = _run_cram_step(tmp_path / 'ok', None)
    assert rc == 0 and len(calls) == 7 and calls[-1] == 'scripts/build_website_index.py'


def test_chain_exports_only_this_bakes_blobs():
    """--all with no window also exported September blobs of 17 dives no
    longer on the site; they have no bake stamp and failed the step."""
    code = _code(CHAIN)
    assert re.search(r'meta_export\.py --all --since \$TS --verify', code)
