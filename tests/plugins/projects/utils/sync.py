"""The sync helpers, on fake module sets and temp source folders, so no
real app module is reloaded."""
import os
import tempfile
import types
from pathlib import Path
from types import SimpleNamespace

import utils.filesystem
from gui.tests import _load_mirror
from plugins.projects.utils import sync

fx = _load_mirror('plugins.projects.utils.vcs')


def _fake_modules(names):
    modules = {}
    for name in names:
        module = types.ModuleType(name)
        module.__file__ = f'/zz_src/{name}.py'
        modules[name] = module
    return modules


def test_sync(main, ui):
    with ui.feature('Plugins/projects/Sync'):
        mtimes = sync.snapshot_mtimes()
        assert os.path.abspath(sync.__file__) in mtimes, (
            "The snapshot misses the sync module's own file")
        assert all(p.endswith('.py') and '__pycache__' not in p
                   for p in mtimes)
        assert sync.changed_files(mtimes, mtimes) == set()
        imports = sync.project_imports(sync)
        assert utils.filesystem in imports, "Its project import isn't listed"
        assert os not in imports and not sync.is_project_module(os)
        assert sync.is_project_module(sync)

    with ui.feature('Plugins/projects/Sync/resolve_module_type_name()'):
        prefixes = [('zz', 'outer'), ('zz.inner', 'inner')]
        for path, expected in (
            ('zz/inner/mod.py', 'inner'),
            ('zz/mod.py', 'outer'),
            ('zzz/mod.py', None),
            ('other/mod.py', None),
            ('zz/inner/_private.py', None),
            ('zz/inner/__init__.py', None),
            ('zz/inner/base.py', None),
        ):
            got = sync.resolve_module_type_name(path, prefixes)
            assert got == expected, f"{path} -> {got!r}, not {expected!r}"

        for path, expected in (
            ('plugins/projects/core/web_stacks/node.py', 'web_stacks'),
            ('plugins/projects/gui/project_types/website.py',
             'project_types'),
            ('plugins/projects/core/web_stacks/base.py', None),
        ):
            got = sync.resolve_module_type_name(path)
            assert got == expected, f"{path} -> {got!r}, not {expected!r}"

    with ui.feature('Plugins/projects/Sync/changed_files()'):
        old = {'/a.py': 1.0, '/b.py': 2.0, '/gone.py': 3.0}
        new = {'/a.py': 1.0, '/b.py': 2.5, '/c.py': 1.0}
        assert sync.changed_files(old, new) == {'/b.py', '/c.py'}

        app = Path(tempfile.mkdtemp(prefix='zz_sync_')).resolve()
        try:
            fx._write(app, {'src/a.py': '', 'src/pkg/b.py': '',
                            'src/notes.txt': '', 'src/__pycache__/c.py': ''})
            with fx._patched(sync, get_application_path=lambda: str(app)):
                before = sync.snapshot_mtimes()
                src = app / 'src'
                assert set(before) == {str(src / 'a.py'),
                                       str(src / 'pkg' / 'b.py')}, before
                os.utime(src / 'a.py', (1, 1))
                fx._write(app, {'src/pkg/new.py': '', 'src/new.txt': ''})
                changed = sync.changed_files(before, sync.snapshot_mtimes())
            assert changed == {str(src / 'a.py'),
                               str(src / 'pkg' / 'new.py')}, changed
        finally:
            fx._remove(app)

    with ui.feature('Plugins/projects/Sync/reload_stale()'):
        imports = {
            'gui.main': ['zz_a'],
            'zz_a': ['zz_b'],
            'zz_b': [],
            'zz_c': [],
            'zz_d': ['zz_c'],
            'zz_e': ['zz_f'],
            'zz_f': ['zz_e'],
        }
        modules = _fake_modules(imports)
        changed = {modules[name].__file__
                   for name in ('gui.main', 'zz_b', 'zz_f')}
        reloaded = []
        with fx._patched(
            sync,
            project_imports=lambda m: [modules[n] for n in imports[m.__name__]],
            importlib=SimpleNamespace(
                reload=lambda m: reloaded.append(m.__name__)),
        ):
            sync.reload_stale(list(modules.values()), changed)
        assert reloaded == ['zz_b', 'zz_a', 'zz_f', 'zz_e'], reloaded
