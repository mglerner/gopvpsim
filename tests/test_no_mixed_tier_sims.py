"""No script sims a mixed tier by accident (PLAN2 C3, CRITIQUE2 fix 12).

A tier is the charged policy on BOTH seats of a battle
(``sweep.tier_policies``): PvPoke play is ``pvpoke_dp`` x2, the strat is
``pogodives_dp`` x2. The bug class this guards: a tool that re-sims a
strat cell with the opponent hard-wired to ``pvpoke_dp`` (focal-only
strat, "SP"), which no longer equals the bake's both-seat strat tensor.
Before C3 ``cramorant_mini_sweep.run_slice`` did exactly that
(``for pol in (pv_pol, pg_pol): simulate(..., charged_policy_0=pol,
charged_policy_1=pvpoke_dp)``); ``test_planted_pre_c3_run_slice_is_flagged``
replays that shape.

The rule (ast, not regex): in ``scripts/``, a ``simulate(...)`` call is
flagged when BOTH charged-policy seats resolve to literal tier names
(``pvpoke_dp`` / ``pogodives_dp`` / ``strat_u1_dp``, bare, as an
attribute, inside ``partial(...)``, either branch of an ``a if c else b``,
or through a local name every binding of which resolves, including a
``for`` target over a literal tuple) and the two name sets differ. A seat
that does not resolve (a parameter, ``tier_policies(...)``'s result, a
subscript) is never flagged, so the production sweep (``policy[0]``,
``policy[1]``) and the certifier's configs (``policies[0]``,
``policies[1]``) pass without an entry. Intended mixed-tier sims live in
``ALLOWLIST`` with a reason: the certifier's US / SP / UP controls and the
labs.
"""
import ast
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / 'scripts'
TIER_NAMES = frozenset({'pvpoke_dp', 'pogodives_dp', 'strat_u1_dp'})
SEATS = ('charged_policy_0', 'charged_policy_1')

# 'file.py' allows the whole file; 'file.py:function' one function.
ALLOWLIST = {
    'cramorant_certify.py:sim_cell':
        "the certifier's US / SP / UP controls (strat_u1_dp or pvpoke_dp "
        "facing another tier's opponent) are mixed by definition",
    'cramorant_policy_lab.py':
        'lab: focal knob variants against a chosen opponent policy',
    'cramorant_sensitivity.py':
        'lab: sheet-constant perturbations through the policy lab',
    'statfx_lab.py':
        'lab: move-identity variants under PvPoke play',
    'render_pogodives_strategy_article.py:_sim':
        'out of step until PLAN2 C4: the showcase re-sim is focal-only '
        'strat (opponent on pvpoke_dp); C4 moves it to tier_policies',
}

# Floors (today's counts at C3: 31 simulate calls, 15 with both seats
# resolved), set below today so a refactor can shrink them a little but a
# scanner that stops seeing calls fails.
MIN_CALLS = 25
MIN_RESOLVED = 10


def _name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


class _Scope:
    def __init__(self, node, parent):
        self.node, self.parent = node, parent
        self.bindings = {}      # name -> list of binding exprs (None = opaque)


def _own_nodes(node):
    """Nodes in ``node``'s own scope (not inside nested defs / lambdas)."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef,
                              ast.ClassDef, ast.Lambda)):
            continue
        yield child
        yield from _own_nodes(child)


def _bind(scope, target, value):
    if isinstance(target, ast.Name):
        scope.bindings.setdefault(target.id, []).append(value)
    elif isinstance(target, (ast.Tuple, ast.List, ast.Starred)):
        for t in ast.walk(target):
            if isinstance(t, ast.Name):
                scope.bindings.setdefault(t.id, []).append(None)


def _collect(scope):
    node = scope.node
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        a = node.args
        for arg in a.posonlyargs + a.args + a.kwonlyargs + [a.vararg, a.kwarg]:
            if arg is not None:
                scope.bindings.setdefault(arg.arg, []).append(None)
    for n in _own_nodes(node):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                _bind(scope, t, n.value)
        elif isinstance(n, ast.AnnAssign) and n.value is not None:
            _bind(scope, n.target, n.value)
        elif isinstance(n, (ast.AugAssign, ast.NamedExpr)):
            _bind(scope, n.target, None)
        elif isinstance(n, (ast.For, ast.AsyncFor)):
            if (isinstance(n.target, ast.Name)
                    and isinstance(n.iter, (ast.Tuple, ast.List))):
                for elt in n.iter.elts:
                    _bind(scope, n.target, elt)
            else:
                _bind(scope, n.target, None)
        elif isinstance(n, ast.withitem) and n.optional_vars is not None:
            _bind(scope, n.optional_vars, None)
        elif isinstance(n, ast.comprehension):
            _bind(scope, n.target, None)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for al in n.names:
                nm = (al.asname or al.name).split('.')[0]
                # `from gopvpsim.battle import pvpoke_dp` binds the tier name.
                scope.bindings.setdefault(nm, []).append(
                    'tier' if al.name in TIER_NAMES and not al.asname else None)


def _lookup(scope, name):
    while scope is not None:
        if name in scope.bindings:
            return scope, scope.bindings[name]
        scope = scope.parent
    return None, None


def _resolve(expr, scope, seen=frozenset()):
    """frozenset of tier names ``expr`` can be, or None (opaque)."""
    if expr is None:
        return None
    if isinstance(expr, ast.IfExp):
        a = _resolve(expr.body, scope, seen)
        b = _resolve(expr.orelse, scope, seen)
        return None if a is None or b is None else a | b
    if (isinstance(expr, ast.Call) and _name(expr.func) == 'partial'
            and expr.args):
        return _resolve(expr.args[0], scope, seen)
    if isinstance(expr, ast.Attribute):
        return frozenset({expr.attr}) if expr.attr in TIER_NAMES else None
    if isinstance(expr, ast.Name):
        where, vals = _lookup(scope, expr.id)
        if vals is None:
            return frozenset({expr.id}) if expr.id in TIER_NAMES else None
        if (expr.id, id(where)) in seen:
            return None
        out = frozenset()
        for v in vals:
            if v == 'tier':
                out |= {expr.id}
                continue
            r = _resolve(v, where, seen | {(expr.id, id(where))})
            if r is None:
                return None
            out |= r
        return out or None
    return None


def scan_source(src, filename='<planted>'):
    """(calls, resolved, hits): every simulate() call, those with both
    seats resolved, and the flagged ones as (filename, function, line,
    seat-0 names, seat-1 names)."""
    tree = ast.parse(src, filename)
    calls, resolved, hits = [], [], []

    def visit(node, scope, func):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef,
                                  ast.Lambda)):
                inner = _Scope(child, scope)
                _collect(inner)
                visit(child, inner, getattr(child, 'name', func))
                continue
            if isinstance(child, ast.ClassDef):
                visit(child, scope, func)
                continue
            if (isinstance(child, ast.Call)
                    and _name(child.func) == 'simulate'):
                calls.append(child)
                kw = {k.arg: k.value for k in child.keywords if k.arg}
                seats = [_resolve(kw.get(s), scope) for s in SEATS]
                if None not in seats:
                    resolved.append(child)
                    if seats[0] != seats[1]:
                        hits.append((filename, func, child.lineno,
                                     sorted(seats[0]), sorted(seats[1])))
            visit(child, scope, func)

    top = _Scope(tree, None)
    _collect(top)
    visit(tree, top, '<module>')
    return calls, resolved, hits


def scan_scripts():
    calls, resolved, hits = [], [], []
    for path in sorted(SCRIPTS.rglob('*.py')):
        rel = path.relative_to(SCRIPTS).as_posix()
        c, r, h = scan_source(path.read_text(), rel)
        calls += c
        resolved += r
        hits += h
    return calls, resolved, hits


def _allowed(hit):
    fname, func = hit[0], hit[1]
    return fname in ALLOWLIST or f'{fname}:{func}' in ALLOWLIST


def test_no_mixed_tier_sim_outside_the_allowlist():
    calls, resolved, hits = scan_scripts()
    assert len(calls) >= MIN_CALLS, len(calls)
    assert len(resolved) >= MIN_RESOLVED, len(resolved)
    bad = [h for h in hits if not _allowed(h)]
    assert bad == [], (
        'simulate() with a different literal tier on each seat (mixed '
        'tier); use sweep.tier_policies, or add an ALLOWLIST entry with '
        f'the reason: {bad}')


def test_allowlist_entries_name_real_code():
    for key in ALLOWLIST:
        fname, _, func = key.partition(':')
        path = SCRIPTS / fname
        assert path.exists(), key
        if func:
            tree = ast.parse(path.read_text())
            assert any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                       and n.name == func for n in ast.walk(tree)), key


# --- scanner self-tests: planted positive and negative controls ----------

_PRE_C3_RUN_SLICE = '''
import functools
from gopvpsim.battle import pogodives_dp, pvpoke_dp, simulate

def run_slice(cram, opp, bait):
    pv_pol = pvpoke_dp if bait == 'bait' else functools.partial(pvpoke_dp, bait_shields=False)
    pg_pol = pogodives_dp if bait == 'bait' else functools.partial(pogodives_dp, bait_shields=False)
    for pol in (pv_pol, pg_pol):
        r = simulate(cram, opp, charged_policy_0=pol,
                     charged_policy_1=pvpoke_dp, log=False)
'''


def test_planted_pre_c3_run_slice_is_flagged():
    """The shape cramorant_mini_sweep.run_slice had before C3."""
    _c, _r, hits = scan_source(_PRE_C3_RUN_SLICE)
    assert [(h[1], h[3], h[4]) for h in hits] == [
        ('run_slice', ['pogodives_dp', 'pvpoke_dp'], ['pvpoke_dp'])]


@pytest.mark.parametrize('seat0, seat1', [
    ('pogodives_dp', 'pvpoke_dp'),
    ('functools.partial(pogodives_dp, bait_shields=False)', 'pvpoke_dp'),
    ('B.strat_u1_dp', 'B.pvpoke_dp'),
    ('pogodives_dp if x else pvpoke_dp', 'pvpoke_dp'),
    ('pvpoke_dp', 'pogodives_dp'),
])
def test_planted_mixed_calls_are_flagged(seat0, seat1):
    src = ('import functools\nimport gopvpsim.battle as B\n'
           'from gopvpsim.battle import pogodives_dp, pvpoke_dp, simulate, '
           'strat_u1_dp\n'
           f'def f(a, b, x):\n    simulate(a, b, charged_policy_0={seat0}, '
           f'charged_policy_1={seat1})\n')
    _c, _r, hits = scan_source(src)
    assert len(hits) == 1


@pytest.mark.parametrize('body', [
    # the sweep's shape: tier_policies' result is opaque
    'pol = tier_policies(t, True)\n'
    '    simulate(a, b, charged_policy_0=pol[0], charged_policy_1=pol[1])',
    # PvPoke play with the focal's no-bait partial: one tier
    'p = pvpoke_dp if x else functools.partial(pvpoke_dp, bait_shields=False)\n'
    '    simulate(a, b, charged_policy_0=p, charged_policy_1=pvpoke_dp)',
    # a parameter seat is never flagged
    'simulate(a, b, charged_policy_0=x, charged_policy_1=pvpoke_dp)',
    'simulate(a, b, charged_policy_0=pogodives_dp, '
    'charged_policy_1=pogodives_dp)',
])
def test_planted_single_tier_calls_pass(body):
    src = ('import functools\n'
           'from gopvpsim.battle import pogodives_dp, pvpoke_dp, simulate\n'
           f'def f(a, b, x, t):\n    {body}\n')
    calls, _r, hits = scan_source(src)
    assert len(calls) == 1 and hits == []


def test_production_sweep_passes_without_an_entry():
    """CRITIQUE2 F7: the guard must not need to allowlist the code it
    protects. sweep.py's simulate calls are seen and not flagged."""
    path = SCRIPTS / 'deep_dive_lib' / 'sweep.py'
    calls, _r, hits = scan_source(path.read_text(), 'deep_dive_lib/sweep.py')
    assert len(calls) >= 2 and hits == []
