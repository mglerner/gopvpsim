"""publish_website.sh and overnight_redive.sh build what a publish needs.

2026-12-07: the first Meta Explorer bake ended with the publish gate red
(the chain re-rendered the Cramorant pages but never ran the post-bake
certification), and publish_website.sh rebuilt the index but not the Meta
Explorer page, so a change to the page's code needed a bake to ship.
"""
import re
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


def test_chain_certifies_cramorant_before_the_ship_gates():
    code = _code(CHAIN)
    step = re.search(r'step "Rebuilding website index[^"]*" \\\n\s+bash -c "([^"]+)"', code)
    assert step, 'the index step no longer carries the certification'
    cmds = [c.strip() for c in step.group(1).split('&&')]
    assert [c.split()[1] for c in cmds] == [
        'scripts/cramorant_certify.py', 'scripts/render_pogodives_strategy_article.py',
        'scripts/cramorant_certify.py', 'scripts/build_website_index.py']
    assert '--out userdata/certify/cramorant_record.json' in cmds[0] and '--selftest' in cmds[0]
    assert '--check-record userdata/certify/cramorant_record.json' in cmds[2]
    assert step.start() < code.index('run_ship_gates.py')
    # the record path is the one the publish gate reads
    assert 'userdata/certify/cramorant_record.json' in PUBLISH


def test_chain_exports_only_this_bakes_blobs():
    """--all with no window also exported September blobs of 17 dives no
    longer on the site; they have no bake stamp and failed the step."""
    code = _code(CHAIN)
    assert re.search(r'meta_export\.py --all --since \$TS --verify', code)
