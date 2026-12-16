"""Cyclomatic complexity of Python source, per function.

Each function scores 1, plus 1 per decision point: ``if``/``elif``,
ternaries, loops (and their ``else``), ``except`` handlers, ``match``
cases, comprehension ``for`` and ``if`` clauses, and each extra boolean
operand. Nested functions are scored separately; lambdas count towards
the function they're in.

Each function also gets its length in lines, and its deepest nesting of
blocks, where an ``elif`` doesn't nest deeper than its ``if``.
"""

import ast
import os
import subprocess
from collections import Counter

FUNCTION_NODES = {ast.FunctionDef, ast.AsyncFunctionDef}
NESTING_NODES = {
    ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith,
    ast.Try, ast.TryStar, ast.Match,
}
BRANCH_NODES = {ast.If, ast.IfExp, ast.ExceptHandler, ast.match_case}
LOOP_NODES = {ast.For, ast.AsyncFor, ast.While}
CHURN_DAYS = 90

_file_cache = {}


def git_churn(working_dir, days=CHURN_DAYS):
    """Commits per file in the last *days*, keyed by path relative to
    *working_dir*, or None if it isn't in a git repo."""
    result = subprocess.run(
        ['git', '-c', 'core.quotePath=false', 'log', f'--since={days}.days',
         '--format=', '--name-only', '--relative', '--', '.'],
        cwd=working_dir, capture_output=True, text=True,
    )
    if result.returncode != 0:
        return None
    return Counter(filter(None, result.stdout.splitlines()))


def score_functions(tree, rel_path):
    """Rows for every function under *tree*, scored in a single walk."""
    rows = []

    def visit(node, prefix, row, depth):
        for field in node._fields:
            value = getattr(node, field)
            if type(value) is not list:
                value = (value,)
            for child in value:
                if not isinstance(child, ast.AST) or not child._fields:
                    continue
                kind = type(child)
                if kind in FUNCTION_NODES:
                    qualname = prefix + child.name
                    rows.append(child_row := {
                        'path': rel_path,
                        'qualname': qualname,
                        'line': child.lineno,
                        'complexity': 1,
                        'loc': child.end_lineno - child.lineno + 1,
                        'depth': 0,
                    })
                    visit(child, qualname + '.', child_row, 0)
                elif kind is ast.ClassDef:
                    visit(child, f'{prefix}{child.name}.', None, 0)
                elif row is None:
                    visit(child, prefix, None, 0)
                else:
                    if kind in BRANCH_NODES:
                        row['complexity'] += 1
                    elif kind in LOOP_NODES:
                        row['complexity'] += 1 + bool(child.orelse)
                    elif kind is ast.BoolOp:
                        row['complexity'] += len(child.values) - 1
                    elif kind is ast.comprehension:
                        row['complexity'] += 1 + len(child.ifs)
                    is_elif = (kind is ast.If and field == 'orelse'
                               and type(node) is ast.If and len(value) == 1)
                    if kind in NESTING_NODES and not is_elif:
                        row['depth'] = max(row['depth'], depth + 1)
                        visit(child, prefix, row, depth + 1)
                    else:
                        visit(child, prefix, row, depth)

    visit(tree, '', None, 0)
    return rows


def score_file(path, rel_path):
    """Score the file at *path*, reusing the last result while its
    modification time and size are unchanged."""
    stat = os.stat(path)
    stamp = (stat.st_mtime_ns, stat.st_size, rel_path)
    cached = _file_cache.get(path)
    if cached and cached[0] == stamp:
        return cached[1]
    try:
        with open(path, 'rb') as f:
            rows = score_functions(ast.parse(f.read(), path), rel_path)
    except (SyntaxError, ValueError) as e:
        rows = [{'path': rel_path, 'error': f'{type(e).__name__}: {e}'}]
    _file_cache[path] = (stamp, rows)
    return rows


def python_complexity(working_dir):
    """Score every function in the ``.py`` files under *working_dir*.

    Returns rows of ``path`` (relative to *working_dir*), ``qualname``,
    ``line``, ``complexity``, ``loc`` and ``depth``, plus a row with an
    ``error`` for each file that doesn't parse.
    """
    rows = []
    for dirpath, dirnames, filenames in os.walk(working_dir):
        dirnames[:] = [
            d for d in dirnames
            if d != '__pycache__' and not d.startswith('.')
        ]
        for filename in filenames:
            if filename.endswith('.py'):
                path = os.path.join(dirpath, filename)
                rows.extend(
                    score_file(path, os.path.relpath(path, working_dir))
                )
    return rows
