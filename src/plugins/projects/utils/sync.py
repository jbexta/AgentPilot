"""Sync utilities for the Application project type.

Provides functions to map source files to module types, detect changed
files, and reload the stale modules.
"""

import ast
import importlib
import inspect
import os
import sys

from utils.filesystem import get_application_path


def module_type_prefixes():
    """Return ``(dotted_prefix, module_type_name)`` pairs for every
    registered type controller: its ``load_to_path`` plus the plugin
    folders it loads from (``get_plugin_module_dirs``).
    """
    from gui import system

    prefixes = []
    for name, controller in system.manager.modules.type_controllers.items():
        load_path = getattr(controller, 'load_to_path', None)
        if not load_path:
            continue
        prefixes.append((load_path, name))
        prefixes.extend(
            (dotted, name)
            for _, dotted in controller.get_plugin_module_dirs()
        )
    return prefixes


def resolve_module_type_name(relative_path, prefixes=None):
    """Map a file's relative path to its module type name.

    Uses longest-prefix matching against ``module_type_prefixes()``.
    Skips files whose basename starts with ``_`` or equals ``base.py``.

    Parameters
    ----------
    relative_path : str
        Path relative to ``src/``, e.g. ``plugins/workflows/providers/litellm.py``.
    prefixes : list, optional
        Precomputed ``module_type_prefixes()``, for resolving many files.

    Returns
    -------
    str or None
        The module type name, ``None`` if the file cannot be mapped.
    """
    basename = os.path.basename(relative_path)
    if basename.startswith('_') or basename == 'base.py':
        return None

    # Convert file path to dotted module path (strip .py)
    module_dotted = relative_path.replace(os.sep, '.').replace('/', '.')
    if module_dotted.endswith('.py'):
        module_dotted = module_dotted[:-3]

    best_match = None
    best_len = 0
    for prefix, name in prefixes or module_type_prefixes():
        if module_dotted.startswith(prefix + '.') and len(prefix) > best_len:
            best_len = len(prefix)
            best_match = name
    return best_match


def is_project_module(module):
    path = getattr(module, '__file__', None)
    if getattr(sys, 'frozen', False):
        return bool(path) and module.__name__.split('.')[0] in ('core', 'gui', 'plugins', 'utils')
    src_dir = os.path.join(get_application_path(), 'src') + os.sep
    return bool(path) and os.path.abspath(path).startswith(src_dir)


def project_modules(names):
    return [
        sys.modules[n] for n in names
        if n in sys.modules and is_project_module(sys.modules[n])
    ]


def project_imports(module):
    """Return the project modules referenced by *module*'s globals."""
    names = {
        v.__name__ if inspect.ismodule(v) else v.__module__
        for v in vars(module).values()
        if inspect.ismodule(v) or inspect.isclass(v) or inspect.isfunction(v)
    }
    return project_modules(names - {module.__name__})


def source_imports(module):
    """Return the project modules imported by *module*'s source on disk,
    which can differ from its loaded globals once the file is edited."""
    with open(module.__file__, 'rb') as f:
        tree = ast.parse(f.read())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f'{node.module}.{a.name}' for a in node.names)
    return project_modules(names - {module.__name__})


def snapshot_mtimes():
    """Return ``{path: mtime}`` for every ``.py`` file under ``src``."""
    src_dir = os.path.join(get_application_path(), 'src')
    mtimes = {}
    for dirpath, dirnames, filenames in os.walk(src_dir):
        dirnames[:] = [d for d in dirnames if d != '__pycache__']
        for fn in filenames:
            if fn.endswith('.py'):
                fp = os.path.abspath(os.path.join(dirpath, fn))
                mtimes[fp] = os.path.getmtime(fp)
    return mtimes


def changed_files(old, new):
    """Return the files added or changed between two mtime snapshots."""
    return {fp for fp, mtime in new.items() if old.get(fp) != mtime}


def reload_stale(modules, changed):
    """Reload each module whose file is in *changed*, or importing one that
    is, dependencies first. Return the names of the reloaded modules."""
    stale = {}

    def visit(module):
        name = module.__name__
        if name not in stale:
            stale[name] = False
            if name == 'gui.main':
                return False
            is_changed = os.path.abspath(module.__file__) in changed
            deps = project_imports(module) + (
                source_imports(module) if is_changed else [])
            deps_stale = [visit(dep) for dep in deps]
            stale[name] = any(deps_stale) or is_changed
            if stale[name]:
                importlib.reload(module)
        return stale[name]

    for module in modules:
        visit(module)
    return {name for name, is_stale in stale.items() if is_stale}
