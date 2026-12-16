"""The frozen build's editable copy of the app source, in `<app dir>/src`.

Modules are written from their database rows, other files from the source
shipped with the build. A module's row is its trusted copy: in-app writes,
by the file explorer or an agent's tool call, save the row at once, so a
module file that differs from its row was changed outside the app, and is
only saved once the user accepts it. Other files need a rebuilt app.
"""
import asyncio
import difflib
import functools
import json
import os
import sys
import time
from pathlib import Path

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QLabel, QListWidget, QMessageBox,
    QPlainTextEdit, QSplitter,
)

from utils import module_cipher, sql
from utils.filesystem import get_application_path
from utils.helpers import display_message_box, exec_non_modal, get_module_type_folder_id

FOCUS_INTERVAL = 30
TOOL_MATCHER = 'Bash|Edit|Write|MultiEdit|NotebookEdit'

synced = {}  # path -> mtime of its trusted content
reported = {}  # path -> mtime of a change already shown to the user
_before_tool = {}  # tool_use_id -> mtimes before the call
_last_check = 0.0


def is_active():
    return getattr(sys, 'frozen', False)


def mirror_root():
    return Path(get_application_path()) / 'src'


def bundle_root():
    return Path(sys._MEIPASS) / 'src_bundle'


def mtimes():
    from plugins.projects.utils.sync import snapshot_mtimes
    return snapshot_mtimes()


@functools.cache
def type_prefixes():
    from plugins.projects.utils.sync import module_type_prefixes
    return module_type_prefixes()


def module_of(path):
    """`(controller, name)` of the module a mirror file holds, or None."""
    from gui import system
    from plugins.projects.utils.sync import resolve_module_type_name
    relpath = os.path.relpath(path, mirror_root())
    type_name = None if relpath.startswith('..') else resolve_module_type_name(relpath, type_prefixes())
    if type_name is None:
        return None
    return system.manager.modules.type_controllers[type_name], Path(path).stem


def module_row(controller, name):
    """`(id, uuid, name, config, metadata, baked)` of a module, or None."""
    rows = sql.get_results(
        "SELECT id, uuid, name, config, metadata, baked FROM modules WHERE LOWER(name) = ? AND folder_id = ?",
        (name.lower(), get_module_type_folder_id(controller.module_type)))
    return rows[0] if rows else None


def trusted(path):
    """What a mirror file should contain, None if it shouldn't exist."""
    module = module_of(path)
    if module is None:
        bundled = bundle_root() / os.path.relpath(path, mirror_root())
        return bundled.read_text(encoding='utf-8') if bundled.is_file() else None
    row = module_row(*module)
    if row is None:
        return None
    config = json.loads(row[3])
    if not row[5]:
        try:
            config = module_cipher.decrypt_config(config, row[1])
        except (ValueError, RuntimeError):
            return None
    return config.get('data', '')


def read(path):
    try:
        return Path(path).read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return None


def write(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding='utf-8')
    synced[str(path)] = path.stat().st_mtime


def save_module(path, content):
    """Save a module file's content to its row, adding the module if new."""
    from gui import system
    from gui.gui_utils.helpers import save_table_config
    controller, name = module_of(path)
    row = module_row(controller, name)
    if row is None:
        system.manager.modules.add(
            name, module_type=controller.module_type,
            config={'load_on_startup': True, 'data': content})
    else:
        if row[5]:
            sql.execute("UPDATE modules SET baked = 0 WHERE id = ?", (row[0],))
        config = {**json.loads(row[3]), 'data': content}
        save_table_config('modules', row[0], json.dumps(config))
    synced[path] = Path(path).stat().st_mtime


def trust(path):
    """Save the modules in a file or folder written in-app."""
    if not is_active():
        return
    path = Path(path)
    for file in path.rglob('*.py') if path.is_dir() else [path]:
        if module_of(str(file)) and file.is_file():
            save_module(str(file), file.read_text(encoding='utf-8'))


def before_tool(tool_id):
    """Note the mirror before an in-app agent's tool call."""
    if is_active():
        _before_tool[tool_id] = mtimes()


def after_tool(tool_id):
    """Trust the files a tool call changed, if they were trusted before it."""
    before = _before_tool.pop(tool_id, None)
    if before is None:
        return
    for path, mtime in mtimes().items():
        old = before.get(path)
        if mtime != old and (old is None or old == synced.get(path)):
            trust(path)


async def before_tool_hook(input_dict, tool_use_id, context):
    before_tool(tool_use_id)
    return {}


async def after_tool_hook(input_dict, tool_use_id, context):
    after_tool(tool_use_id)
    return {}


def write_missing():
    from gui import system
    from gui.pages.modules import get_module_abs_path
    expected = {mirror_root() / p.relative_to(bundle_root()) for p in bundle_root().rglob('*.py')}
    for controller in system.manager.modules.type_controllers.values():
        for name, entry in controller.items():
            expected.add(get_module_abs_path(entry[0], module_name=name))
    for path in expected - {None}:
        content = None if path.exists() else trusted(str(path))
        if content is not None:
            write(path, content)


def on_focus(main):
    if is_active() and time.monotonic() - _last_check > FOCUS_INTERVAL and not main.running_chats():
        check(main)


def check(main, startup=False):
    """Restore deleted files, then ask about files changed outside the app
    and reload the modules that changed."""
    global _last_check
    _last_check = time.monotonic()
    type_prefixes.cache_clear()
    if startup:
        write_missing()
        main.main_pages.loaded_mtimes = mtimes()

    external, rebuild = [], []
    current = mtimes()
    for path in current.keys() | synced.keys():
        mtime = current.get(path)
        if mtime is not None and synced.get(path) == mtime:
            continue
        content, expected = read(path), trusted(path)
        if content == expected and mtime is None:
            synced.pop(path, None)
        elif content == expected:
            synced[path] = mtime
        elif content is None:
            write(path, expected)
        elif startup or reported.get(path) != mtime:
            reported[path] = mtime
            (external if module_of(path) else rebuild).append((path, expected, content))

    accepted = []
    if external:
        dialog = ExternalChangesDialog(external)
        exec_non_modal(dialog)
        accepted = dialog.accepted_paths
    if rebuild:
        ask_revert(rebuild)

    for path in accepted:
        main.main_pages.loaded_mtimes.pop(path, None)
    from plugins.projects.utils.sync import changed_files
    if any(map(module_of, changed_files(main.main_pages.loaded_mtimes, mtimes()))):
        asyncio.ensure_future(reload_when_idle(main))


async def reload_when_idle(main):
    while main.running_chats():
        await asyncio.sleep(0.1)
    main.main_pages.reload_modules()


def load_changed_modules(paths):
    """Load the database version of changed modules, for the modules
    importing them to be reloaded with it."""
    for path in paths:
        module = module_of(path)
        row = module and module_row(*module)
        if row and not row[5]:
            controller = module[0]
            controller.load_db_module(controller.db_module_path(row[2]), row[:5] + ('',))


def ask_revert(changes):
    relpaths = '\n'.join(os.path.relpath(path, mirror_root()) for path, _, _ in changes)
    retval = display_message_box(
        icon=QMessageBox.Warning,
        title='Rebuild required',
        text=f'These files changed, but only modules apply without rebuilding the app:\n\n'
             f'{relpaths}\n\nRevert them to the built version?',
        buttons=QMessageBox.Yes | QMessageBox.No,
    )
    if retval == QMessageBox.Yes:
        for path, expected, _ in changes:
            restore(path, expected)


def restore(path, expected):
    if expected is None:
        os.remove(path)
    else:
        write(path, expected)


class ExternalChangesDialog(QDialog):
    """Lists modules changed outside the app with their diffs, to accept
    or reject each."""
    def __init__(self, changes):
        super().__init__()
        self.setWindowTitle('Modules changed outside the app')
        self.resize(900, 600)
        self.changes = {os.path.relpath(change[0], mirror_root()): change for change in changes}
        self.accepted_paths = []

        self.list = QListWidget(self)
        self.list.addItems(self.changes)
        self.diff = QPlainTextEdit(self)
        self.diff.setReadOnly(True)
        self.diff.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.list.currentTextChanged.connect(self.show_diff)
        splitter = QSplitter(self)
        splitter.addWidget(self.list)
        splitter.addWidget(self.diff)
        splitter.setSizes([250, 650])

        buttons = QDialogButtonBox(self)
        for text, target in (
                ('Accept', lambda: self.resolve(self.list.currentItem(), True)),
                ('Reject', lambda: self.resolve(self.list.currentItem(), False)),
                ('Accept all', self.accept_all)):
            buttons.addButton(text, QDialogButtonBox.ActionRole).clicked.connect(target)

        from gui.gui_utils.layouts import CVBoxLayout
        self.layout = CVBoxLayout(self)
        self.layout.addWidget(QLabel(
            'These modules were changed outside the app. Accept a change to '
            'run it, or reject it to restore the file.'))
        self.layout.addWidget(splitter)
        self.layout.addWidget(buttons)
        self.list.setCurrentRow(0)

    def show_diff(self, relpath):
        if relpath not in self.changes:
            return
        _, expected, content = self.changes[relpath]
        self.diff.setPlainText(''.join(difflib.unified_diff(
            (expected or '').splitlines(True), content.splitlines(True), 'app', 'file')))

    def resolve(self, item, accept):
        if item is None:
            return
        path, expected, content = self.changes.pop(item.text())
        if accept:
            save_module(path, content)
            self.accepted_paths.append(path)
        else:
            restore(path, expected)
        self.list.takeItem(self.list.row(item))
        if not self.changes:
            self.accept()

    def accept_all(self):
        while self.list.count():
            self.resolve(self.list.item(0), True)
