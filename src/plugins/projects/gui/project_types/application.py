import ast
import os
import re
import subprocess
import textwrap
import time
from pathlib import Path
from typing import NamedTuple

# from PySide6.QtCore import QTimer
import yaml
from PySide6.QtCore import QEvent, QProcess, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QDialog, QInputDialog, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
    QSplitter, QTreeWidget, QTreeWidgetItem, QWidget,
)

from gui import system
from gui.gui_utils.base_tree_widget import BaseTreeWidget
from gui.gui_utils.helpers import (
    colorize_pixmap, safe_single_shot, set_style_property,
)
from gui.gui_utils.icon_button import IconButton
from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout
from gui.widgets.config_fields import ConfigFields
from gui.widgets.config_joined import ConfigJoined
from gui.widgets.config_tree import ConfigTree
from gui.widgets.config_widget import ConfigWidget
from plugins.projects.gui.project_types.python import PythonProject
from plugins.projects.utils.sync import (
    module_type_prefixes, resolve_module_type_name,
)
# from plugins.projects.utils.sync import sync_file_to_db
from utils.helpers import (
    block_signals, display_message, display_message_box, exec_non_modal,
    get_text, set_module_type,
)

class TestStep(NamedTuple):
    index: int
    name: str
    code: str


class StepCall(NamedTuple):
    hook: ast.FunctionDef
    block: ast.With
    call: ast.Call
    start: int
    end: int


@set_module_type(module_type='Project_types')
class ApplicationProject(PythonProject):
    def __init__(self, parent):
        super().__init__(parent=parent)

        side_tabs = self.widgets[1]
        side_tabs.pages['Features'] = self.Application_Features(
            parent=side_tabs
        )
        side_tabs.pages['Tests']= self.Application_Tests(parent=side_tabs)
        side_tabs.pages['Context'] = side_tabs.pages.pop('Context')
        # self._file_mtimes = {}
        # self._poll_timer = QTimer(self)
        # self._poll_timer.timeout.connect(self._poll_files)

    def load_config(self, json_config=None):
        super().load_config(json_config)
        config = self.get_config()
        working_dir = config.get('working_dir', '')
        if working_dir and not os.path.isdir(working_dir):
            subprocess.run(
                ['git', 'clone',
                 'https://github.com/jbexta/AgentPilot.git',
                 working_dir],
                check=True,
            )
        # self._poll_timer.stop()
        # self._file_mtimes.clear()
        # src_dir = os.path.join(working_dir, 'src') if working_dir else ''
        # if src_dir and os.path.isdir(src_dir):
        #     self._src_base = working_dir
        #     self._seed_mtimes(src_dir)
        #     self._poll_timer.start(2000)

    # def _seed_mtimes(self, src_dir):
    #     """Record current mtimes for all ``.py`` files under *src_dir*."""
    #     for dirpath, dirnames, filenames in os.walk(src_dir):
    #         dirnames[:] = [d for d in dirnames if d != '__pycache__']
    #         for fn in filenames:
    #             if fn.endswith('.py'):
    #                 fp = os.path.join(dirpath, fn)
    #                 try:
    #                     self._file_mtimes[fp] = os.path.getmtime(fp)
    #                 except OSError:
    #                     pass
    #
    # def _poll_files(self):
    #     """Detect modified ``.py`` files and sync changes to the DB."""
    #     src_dir = os.path.join(self._src_base, 'src')
    #     for dirpath, dirnames, filenames in os.walk(src_dir):
    #         dirnames[:] = [d for d in dirnames if d != '__pycache__']
    #         for fn in filenames:
    #             if not fn.endswith('.py'):
    #                 continue
    #             fp = os.path.join(dirpath, fn)
    #             try:
    #                 mtime = os.path.getmtime(fp)
    #             except OSError:
    #                 continue
    #             prev = self._file_mtimes.get(fp)
    #             if prev is not None and mtime != prev:
    #                 sync_file_to_db(fp, src_base=self._src_base)
    #             self._file_mtimes[fp] = mtime

    class Application_Features(ConfigTree):
        """The features in ``features.yaml``, at the project's root.

        Each feature is a mapping of its sub-features by name, with an
        optional ``desc``. Every change rewrites the file.
        """
        PATH_ROLE = Qt.UserRole + 1
        STEP = re.compile(r"""ui\.feature\((['"])(.*?)\1""")

        def __init__(self, parent):
            tests_tree = ApplicationProject.Application_Tests.Module_Tests_Tree
            super().__init__(
                parent=parent,
                schema=[
                    {
                        'text': 'Feature',
                        'key': 'name',
                        'type': str,
                        'width': 200,
                    },
                    {
                        'text': 'Description',
                        'key': 'desc',
                        'type': str,
                        'stretch': True,
                        'multiline': True,
                    },
                    {
                        'text': 'Test',
                        'key': 'test',
                        'type': str,
                        'width': 200,
                    },
                ],
                tree_class=tests_tree.Steps_Tree,
                extra_buttons=[
                    {
                        'text': 'Refresh',
                        'icon_path': ':/resources/icon-refresh.png',
                        'target': lambda: self.load(),
                    },
                ],
            )
            self.propagate_config = False
            self.path = None
            self.data = {}

            self.code_popup = tests_tree.Test_Step_Widget.Code_Field(
                parent=self
            )
            self.code_popup.setWindowFlags(
                Qt.ToolTip | Qt.FramelessWindowHint
            )
            self.code_popup.setAttribute(Qt.WA_ShowWithoutActivating)
            self.code_popup.setFixedSize(600, 320)
            self.code_popup.build_schema()
            self.hovered_item = None
            self.tree.viewport().setMouseTracking(True)
            self.tree.viewport().installEventFilter(self)

        def eventFilter(self, watched, event):
            if event.type() == QEvent.MouseMove:
                pos = event.position().toPoint()
                item = self.tree.itemAt(pos)
                if item is None or self.tree.columnAt(pos.x()) != 2:
                    item = None
                self.show_code(item)
            elif event.type() == QEvent.Leave:
                self.show_code(None)
            return super().eventFilter(watched, event)

        def show_code(self, item):
            """Show the code of the hovered item's test in a popup under
            its row, or above it at the bottom of the screen."""
            if item is self.hovered_item:
                return
            self.hovered_item = item
            code = item.data(2, Qt.UserRole) if item else ''
            self.code_popup.setVisible(bool(code))
            if not code:
                return
            self.code_popup.load_config({'code': code})
            self.code_popup.load()
            row = self.tree.visualItemRect(item)
            pos = self.tree.viewport().mapToGlobal(row.bottomLeft())
            if pos.y() + self.code_popup.height() > (
                self.screen().geometry().bottom()
            ):
                pos.setY(pos.y() - row.height() - self.code_popup.height())
            self.code_popup.move(pos)

        @staticmethod
        def sub_features(mapping):
            return [
                (name, value) for name, value in mapping.items()
                if name != 'desc'
            ]

        @staticmethod
        def mapping_at(data, path):
            for name in path:
                data = data[name]
            return data

        @staticmethod
        def replace_entries(mapping, entries):
            """Refill ``mapping``'s sub-features with ``entries``,
            refusing duplicate names."""
            names = [name for name, _ in entries]
            duplicate = next(
                (name for name in names if names.count(name) > 1), None
            )
            if duplicate is not None:
                raise ValueError(f"'{duplicate}' already exists there")
            if 'desc' in names:
                raise ValueError("a feature can't be named 'desc'")
            desc = {key: mapping[key] for key in mapping if key == 'desc'}
            mapping.clear()
            mapping.update(desc)
            mapping.update(entries)

        def plugin_paths(self):
            """The ``features.yaml`` of each plugin, by its folder name."""
            plugins_dir = self.path.parent / 'src' / 'plugins'
            return {
                folder.name: folder / 'features.yaml'
                for folder in sorted(plugins_dir.glob('[!_]*/'))
            }

        def files(self, data):
            """``data`` split into the features of each file, by path.
            Each plugin under ``Plugins`` goes to its own file."""
            plugins = {
                name: path for name, path in self.plugin_paths().items()
                if name in data.get('Plugins', {})
            }
            files = {
                path: data['Plugins'][name] for name, path in plugins.items()
            }
            files[self.path] = dict(data)
            if plugins:
                files[self.path]['Plugins'] = {
                    name: value for name, value in data['Plugins'].items()
                    if name not in plugins
                }
            return files

        def read_data(self):
            """The features of the project's ``features.yaml``, with each
            plugin's own nested under ``Plugins``, when it has that."""
            def check(mapping):
                if not isinstance(mapping, dict):
                    raise ValueError('expected a mapping of features')
                if not isinstance(mapping.get('desc', ''), str):
                    raise ValueError('a desc is not text')
                for name, value in self.sub_features(mapping):
                    if not isinstance(name, str) or not isinstance(
                        value, dict
                    ):
                        raise ValueError(f'{name!r} is not a feature')
                    check(value)

            def read_file(path):
                if not path.is_file():
                    return {}
                features = yaml.safe_load(
                    path.read_text(encoding='utf-8')
                ) or {}
                check(features)
                return features

            data = read_file(self.path)
            if 'Plugins' in data:
                for name, path in self.plugin_paths().items():
                    data['Plugins'][name] = read_file(path)
            return data

        def read_current(self):
            """The files' features, if they still match the loaded ones,
            as item paths are only valid until then."""
            if self.path is None:
                raise ValueError('the project has no path')
            data = self.read_data()
            if data != self.data:
                raise ValueError('it changed since the features were loaded')
            return data

        def write(self, data):
            """Write the files whose features changed."""
            def dump(features):
                return yaml.safe_dump(
                    features, sort_keys=False, allow_unicode=True
                )

            loaded = self.files(self.data)
            for path, features in self.files(data).items():
                if dump(features) != dump(loaded.get(path, {})):
                    path.write_text(dump(features), encoding='utf-8')

        def warn(self, error):
            display_message(
                f"Can't change features.yaml: {error}",
                'Features',
                QMessageBox.Warning,
            )

        def descriptions(self, mapping=None, prefix=''):
            """The ``desc`` of each loaded feature, by its path."""
            found = {}
            for name, value in self.sub_features(
                self.data if mapping is None else mapping
            ):
                found[prefix + name] = value.get('desc', '')
                found.update(self.descriptions(value, f'{prefix}{name}/'))
            return found

        def steps(self):
            """The test file and code of each feature's ``ui.feature()``
            step."""
            tests_tree = ApplicationProject.Application_Tests.Module_Tests_Tree
            tests_dir = self.path.parent / 'tests'
            return {
                step.name: (str(file.relative_to(tests_dir)), step.code)
                for file in sorted(tests_dir.rglob('*.py'))
                for step in tests_tree.read_steps(file)
            }

        def renames(self):
            """The new path of each feature whose item was renamed or
            moved, by its loaded path."""
            def new_path(item):
                parent = item.parent()
                prefix = f'{new_path(parent)}/' if parent else ''
                return prefix + item.text(0).strip()

            paths = {
                '/'.join(item.data(0, self.PATH_ROLE)): new_path(item)
                for item in self.tree.findItems(
                    '', Qt.MatchContains | Qt.MatchRecursive
                )
            }
            return {old: new for old, new in paths.items() if old != new}

        def save(self, change, select=None, renames=None):
            """Apply ``change`` to the files' features and write them,
            pointing the steps of ``renames`` at their new paths, then
            reload the tree."""
            try:
                data = self.read_current()
                change(data)
                gone = set(self.files(self.data)) - set(self.files(data))
                if gone:
                    raise ValueError(
                        f"'{gone.pop().parent.name}' is a plugin, which "
                        "can't be moved, renamed or deleted"
                    )
            except (yaml.YAMLError, ValueError) as e:
                self.warn(e)
            else:
                self.write(data)
                tests_dir = self.path.parent / 'tests'
                for file in tests_dir.rglob('*.py') if renames else ():
                    source = file.read_text(encoding='utf-8')
                    renamed = self.STEP.sub(
                        lambda match: f'ui.feature({renames[match[2]]!r}'
                        if match[2] in renames else match[0],
                        source,
                    )
                    if renamed != source:
                        file.write_text(renamed, encoding='utf-8')
            self.load(select=select)

        def load(self, select=None):
            self.data = {}
            working_dir = self.parent.parent.get_config().get(
                'working_dir', ''
            )
            self.path = (
                Path(working_dir, 'features.yaml') if working_dir else None
            )
            items = {}
            with block_signals(self.tree):
                self.tree.clear()
                if self.path is None:
                    return
                try:
                    self.data = self.read_data()
                except (yaml.YAMLError, ValueError) as e:
                    display_message(
                        f"Can't read features.yaml: {e}",
                        'Features',
                        QMessageBox.Warning,
                    )
                    return
                plugins = {('Plugins', name) for name in self.plugin_paths()}
                steps = self.steps()

                def add_items(parent_item, mapping, parent_path):
                    for name, value in self.sub_features(mapping):
                        path = (*parent_path, name)
                        test, code = steps.get('/'.join(path), ('', ''))
                        item = QTreeWidgetItem(
                            parent_item, [name, value.get('desc', ''), test]
                        )
                        item.setData(2, Qt.UserRole, code)
                        item.setData(0, self.PATH_ROLE, path)
                        item.setFlags(item.flags() | Qt.ItemIsEditable)
                        if path in plugins:
                            item.setFlags(
                                item.flags() & ~Qt.ItemIsDragEnabled
                            )
                        add_items(item, value, path)
                        items[path] = item

                add_items(self.tree.invisibleRootItem(), self.data, ())
            self.tree.expandAll()
            if select in items:
                self.tree.setCurrentItem(items[select])

        def add_item(self):
            """Add a feature named by the user after the selected one,
            else at the end."""
            item = self.tree.currentItem()
            if item is None:
                parent_path, after = (), None
            else:
                *parent_path, after = item.data(0, self.PATH_ROLE)

            name, ok = get_text(self, 'Add Feature', 'Enter a name:')
            name = name.strip()
            if not ok or not name:
                return

            def added(data):
                mapping = self.mapping_at(data, parent_path)
                entries = self.sub_features(mapping)
                position = len(entries) if after is None else (
                    [key for key, _ in entries].index(after) + 1
                )
                entries.insert(position, (name, {'desc': ''}))
                self.replace_entries(mapping, entries)

            self.save(added, select=(*parent_path, name))

        def delete_item(self):
            item = self.tree.currentItem()
            if item is None:
                return
            *parent_path, name = item.data(0, self.PATH_ROLE)
            if item.childCount():
                text = f"Delete the feature '{name}' and its sub-features?"
            else:
                text = f"Delete the feature '{name}'?"
            answer = display_message_box(
                icon=QMessageBox.Warning,
                title='Delete',
                text=text,
                buttons=QMessageBox.Yes | QMessageBox.No,
            )
            if answer == QMessageBox.Yes:
                self.save(
                    lambda data: self.mapping_at(data, parent_path).pop(name)
                )

        def on_cell_edited(self, item):
            path = item.data(0, self.PATH_ROLE)
            *parent_path, old_name = path
            name = item.text(0).strip()
            desc = item.text(1)
            feature = self.mapping_at(self.data, path)
            if desc != feature.get('desc', ''):
                def described(data):
                    mapping = self.mapping_at(data, path)
                    mapping['desc'] = desc
                    self.replace_entries(
                        mapping, self.sub_features(mapping)
                    )

                safe_single_shot(
                    0, lambda: self.save(described, select=path)
                )
                return
            if not name or name == old_name:
                safe_single_shot(
                    0, lambda: self.load(select=(*parent_path, old_name))
                )
                return

            def renamed(data):
                mapping = self.mapping_at(data, parent_path)
                self.replace_entries(mapping, [
                    (name if key == old_name else key, value)
                    for key, value in self.sub_features(mapping)
                ])

            renames = self.renames()
            safe_single_shot(0, lambda: self.save(
                renamed, select=(*parent_path, name), renames=renames
            ))

        def tree_data(self, parent_item, data):
            """The features in tree order, under ``parent_item``, with
            each feature's ``desc`` taken from ``data``."""
            entries = []
            for i in range(parent_item.childCount()):
                child = parent_item.child(i)
                feature = self.mapping_at(data, child.data(0, self.PATH_ROLE))
                value = {
                    key: feature[key] for key in feature if key == 'desc'
                }
                value.update(self.tree_data(child, data))
                entries.append((child.text(0), value))
            mapping = {}
            self.replace_entries(mapping, entries)
            return mapping

        def on_dropped(self):
            def moved(data):
                self.replace_entries(
                    data, list(self.tree_data(
                        self.tree.invisibleRootItem(), data
                    ).items())
                )

            self.save(moved, renames=self.renames())

    class Application_Tests(ConfigWidget):
        """Each module's tests, the generic tests, and the summary of the
        last run."""
        GENERIC_TESTS = 'main_test.py'

        def __init__(self, parent):
            super().__init__(parent=parent)
            self.propagate_config = False
            self.working_dir = ''

            self.run_btn = QPushButton('Run', self)
            self.run_btn.clicked.connect(self.run_tests)
            refresh_btn = IconButton(
                parent=self,
                icon_path=':/resources/icon-refresh.png',
                target=self.load,
                tooltip='Reload tests and results',
            )
            self.status = QLabel(self)

            self.module_tree = QTreeWidget(self)
            self.module_tree.setHeaderLabels(['Module'])
            self.module_tree.itemSelectionChanged.connect(
                self.on_module_selected
            )
            self.module_tree.viewport().setMouseTracking(True)
            self.module_tree.viewport().installEventFilter(self)
            self.hovered_item = None

            self.tests_tree = self.Module_Tests_Tree(parent=self)
            self.tests_tree.build_schema()
            self.tests_tree.hide()

            splitter = QSplitter(Qt.Horizontal, self)
            splitter.setChildrenCollapsible(False)
            splitter.addWidget(self.module_tree)
            splitter.addWidget(self.tests_tree)

            self.process = QProcess(self)
            self.process.setStandardOutputFile(QProcess.nullDevice())
            self.process.setStandardErrorFile(QProcess.nullDevice())
            self.process.finished.connect(lambda *_: self.load())
            self.process.errorOccurred.connect(lambda _: self.load())

            toolbar = CHBoxLayout()
            toolbar.addWidget(self.run_btn)
            toolbar.addWidget(self.status, 1)
            toolbar.addWidget(refresh_btn)

            self.layout = CVBoxLayout(self)
            self.layout.addLayout(toolbar)
            self.layout.addWidget(splitter, 1)

        @property
        def script_path(self):
            return os.path.join(self.working_dir, 'scripts', 'run_tests.sh')

        @staticmethod
        def has_scaffold(module_type):
            """Whether the module type's controller runs tests."""
            controller = system.manager.modules.type_controllers[module_type]
            return hasattr(controller, 'test_all')

        @staticmethod
        def log_summary(path):
            """The summary line of the run written by run_tests.sh, empty
            when the run didn't finish."""
            lines = Path(path).read_text(
                encoding='utf-8', errors='replace'
            ).splitlines()
            return next((
                line for line in reversed(lines)
                if line.startswith('Summary: ')
                or line == 'Tests stopped by user.'
            ), '')

        def load(self):
            self.parent.pages['Features'].load()
            config = self.parent.parent.get_config()
            self.working_dir = config.get('working_dir', '')
            src_dir = os.path.join(self.working_dir, 'src')
            log_path = os.path.join(self.working_dir, 'run_tests.log')

            summary = 'No test run yet'
            if os.path.isfile(log_path):
                summary = self.log_summary(log_path)
                run_time = time.strftime(
                    '%Y-%m-%d %H:%M', time.localtime(os.path.getmtime(log_path))
                )
                summary = f'{run_time}  {summary or "Run did not finish"}'
            if self.process.state() != QProcess.NotRunning:
                summary = 'Running...'
            self.status.setText(summary)

            modules = {}
            prefixes = module_type_prefixes()
            for dirpath, dirnames, filenames in os.walk(src_dir):
                dirnames[:] = sorted(d for d in dirnames if d != '__pycache__')
                for filename in sorted(filenames):
                    if not filename.endswith('.py'):
                        continue
                    rel_path = os.path.relpath(
                        os.path.join(dirpath, filename), src_dir
                    )
                    module_type = resolve_module_type_name(rel_path, prefixes)
                    if module_type:
                        modules.setdefault(module_type, []).append(rel_path)

            self.hovered_item = None
            self.module_tree.clear()
            generic_item = QTreeWidgetItem(self.module_tree, ['Generic'])
            generic_item.setData(0, Qt.UserRole, self.GENERIC_TESTS)
            generic_item.setToolTip(0, f'tests/{self.GENERIC_TESTS}')
            for module_type in sorted(
                modules, key=lambda name: (not self.has_scaffold(name), name)
            ):
                type_item = QTreeWidgetItem(self.module_tree, [module_type])
                if not self.has_scaffold(module_type):
                    type_item.setDisabled(True)
                    continue
                for rel_path in modules[module_type]:
                    name = os.path.splitext(os.path.basename(rel_path))[0]
                    item = QTreeWidgetItem(type_item, [name])
                    item.setData(0, Qt.UserRole, rel_path)
                    item.setToolTip(0, rel_path)
                type_item.setExpanded(module_type == 'pages')

            self.run_btn.setEnabled(
                os.path.isfile(self.script_path)
                and self.process.state() == QProcess.NotRunning
            )

        def run_tests(self):
            dialog = self.Confirm_Dialog(
                self,
                title='Run Tests',
                text=(
                    'Run all tests? This will take a while, and takes over '
                    'your mouse and keyboard until it finishes. Press Esc to '
                    'stop it.'
                ),
                action='Run',
            )
            dialog.accepted.connect(self.start_tests)
            dialog.show()

        def start_tests(self):
            self.process.setWorkingDirectory(self.working_dir)
            self.process.start(self.script_path, [])
            self.run_btn.setEnabled(False)
            self.status.setText('Running...')

        def eventFilter(self, watched, event):
            if event.type() == QEvent.MouseMove:
                self.set_hovered_item(
                    self.module_tree.itemAt(event.position().toPoint())
                )
            elif event.type() == QEvent.Leave:
                self.set_hovered_item(None)
            return super().eventFilter(watched, event)

        def set_hovered_item(self, item):
            """Show an Add scaffold button on a hovered module type that
            has none."""
            if item is not None and not item.isDisabled():
                item = None
            if item is self.hovered_item:
                return
            if self.hovered_item is not None:
                self.module_tree.removeItemWidget(self.hovered_item, 0)
            if item is not None:
                button = QPushButton('Add scaffold')
                button.setProperty('class', 'tree-row-button')
                button.clicked.connect(lambda: self.add_scaffold(item))
                cell = QWidget()
                cell_layout = CHBoxLayout(cell)
                text_width = self.module_tree.fontMetrics().horizontalAdvance(
                    item.text(0)
                )
                cell_layout.setContentsMargins(text_width + 16, 0, 0, 0)
                cell_layout.addWidget(button)
                cell_layout.addStretch(1)
                self.module_tree.setItemWidget(item, 0, cell)
            self.hovered_item = item

        def add_scaffold(self, item):
            dialog = self.Confirm_Dialog(
                self,
                title='Add Test Scaffold',
                text=(
                    f'The {item.text(0)} module type has no test scaffold, '
                    'so its tests never run. Add one to its controller?'
                ),
                action='Add',
            )
            dialog.action_btn.setEnabled(False)
            dialog.show()

        class Confirm_Dialog(QDialog):
            """A message with Cancel and an action button, which accepts."""

            def __init__(self, parent, title, text, action):
                super().__init__(parent)
                self.setObjectName('confirmDialog')
                self.setWindowTitle(title)
                self.setAttribute(Qt.WA_DeleteOnClose)
                self.setFixedWidth(360)

                label = QLabel(text)
                label.setWordWrap(True)

                cancel_btn = QPushButton('Cancel')
                cancel_btn.setProperty('class', 'dialog-button')
                cancel_btn.setAutoDefault(False)
                cancel_btn.clicked.connect(self.reject)
                self.action_btn = QPushButton(action)
                self.action_btn.setProperty('class', 'dialog-button')
                self.action_btn.setProperty('primary', True)
                self.action_btn.setDefault(True)
                self.action_btn.clicked.connect(self.accept)
                button_row = CHBoxLayout()
                button_row.setSpacing(8)
                button_row.addStretch(1)
                button_row.addWidget(cancel_btn)
                button_row.addWidget(self.action_btn)

                self.layout = CVBoxLayout(self)
                self.layout.setContentsMargins(24, 20, 24, 20)
                self.layout.addWidget(label)
                self.layout.addSpacing(18)
                self.layout.addLayout(button_row)

        def on_module_selected(self):
            item = self.module_tree.currentItem()
            rel_path = item.data(0, Qt.UserRole) if item else None
            self.tests_tree.setVisible(rel_path is not None)
            if rel_path is not None:
                working_dir = Path(self.working_dir)
                self.tests_tree.module_path = (
                    None if rel_path == self.GENERIC_TESTS
                    else working_dir / 'src' / rel_path
                )
                self.tests_tree.mirror = working_dir / 'tests' / rel_path
                self.tests_tree.load()

        class Module_Tests_Tree(ConfigTree):
            """The ``with ui.feature():`` steps of a module's test file.

            A step is named by the path of the feature it tests, and shown
            under a folder per feature above it. Adding, deleting and
            moving steps rewrites the test file.
            """
            PATH_SEPARATOR = re.compile(r'(?<=\S)/(?=\S)')
            STEP_ROLE = Qt.UserRole + 1

            def __init__(self, parent):
                super().__init__(
                    parent=parent,
                    schema=[{
                        'text': 'Test',
                        'key': 'name',
                        'type': str,
                        'stretch': True,
                    }],
                    config_widget=self.Test_Step_Widget(parent=self),
                    layout_type='vertical',
                    tree_header_hidden=True,
                    tree_class=self.Steps_Tree,
                )
                self.mirror = None
                self.module_path = None
                self.steps = []
                self.config_widget.hide()

            class Steps_Tree(BaseTreeWidget):
                """Plain Qt drag and drop, without the database moves of
                ``BaseTreeWidget``."""

                def dragMoveEvent(self, event):
                    QTreeWidget.dragMoveEvent(self, event)

                def dropEvent(self, event):
                    QTreeWidget.dropEvent(self, event)
                    safe_single_shot(0, self.parent.on_dropped)

            @staticmethod
            def find_hooks(source):
                return [
                    node for node in ast.parse(source).body
                    if isinstance(node, ast.FunctionDef)
                    and (node.name == 'Scaffolded_Test'
                         or node.name.startswith('test_'))
                ]

            @classmethod
            def find_calls(cls, source):
                """A ``StepCall`` for each ``with ui.feature():`` step. It
                starts at the comment lines just above its block."""
                lines = source.splitlines()
                found = []
                for hook in cls.find_hooks(source):
                    blocks = sorted(
                        (node for node in ast.walk(hook)
                         if isinstance(node, ast.With)
                         and isinstance(
                             call := node.items[0].context_expr, ast.Call
                         )
                         and ast.unparse(call.func) == 'ui.feature'
                         and call.args),
                        key=lambda node: node.lineno,
                    )
                    for block in blocks:
                        start = block.lineno
                        while lines[start - 2].lstrip().startswith('#'):
                            start -= 1
                        found.append(StepCall(
                            hook, block, block.items[0].context_expr,
                            start, block.end_lineno,
                        ))
                return found

            @staticmethod
            def string_value(source, node):
                """A string argument's text, with f-string fields left as
                written. Other expressions give their source."""
                segment = ast.get_source_segment(source, node)
                prefix = re.match(r'[A-Za-z]*', segment).group()
                try:
                    return ast.literal_eval(
                        re.sub('[fF]', '', prefix) + segment[len(prefix):]
                    )
                except (ValueError, SyntaxError):
                    return segment

            @classmethod
            def read_steps(cls, mirror):
                """The steps of a test file, where a step's code is the
                body of its block."""
                source = mirror.read_text(encoding='utf-8')
                lines = source.splitlines()
                return [
                    TestStep(
                        index=index,
                        name=cls.string_value(source, call.args[0]),
                        code=textwrap.dedent(
                            '\n'.join(lines[call.end_lineno:end])
                        ).strip('\n'),
                    )
                    for index, (_, _, call, _, end) in enumerate(
                        cls.find_calls(source)
                    )
                ]

            @classmethod
            def inserted(cls, source, after, name):
                """``source`` with a new step after step ``after``, or at
                the end of the last hook when it's None."""
                lines = source.splitlines(keepends=True)
                if after is None:
                    hook = cls.find_hooks(source)[-1]
                    position, indent = hook.end_lineno, hook.body[0].col_offset
                else:
                    _, block, _, _, position = cls.find_calls(source)[after]
                    indent = block.col_offset
                if not lines[-1].endswith('\n'):
                    lines[-1] += '\n'
                pad = ' ' * indent
                lines.insert(
                    position,
                    f'{pad}with ui.feature({name!r}):\n{pad}    pass\n',
                )
                return ''.join(lines)

            @classmethod
            def removed(cls, source, indexes):
                """``source`` without the given steps. A body left empty
                gets a ``pass``."""
                lines = source.splitlines(keepends=True)
                steps = cls.find_calls(source)
                blocks = [steps[index].block for index in indexes]
                for index in sorted(indexes, reverse=True):
                    hook, block, _, start, end = steps[index]
                    body = next(
                        body for node in ast.walk(hook)
                        for field in ('body', 'orelse', 'finalbody')
                        if isinstance(body := getattr(node, field, None), list)
                        and block in body
                    )
                    emptied = body[0] is block and all(
                        stmt in blocks for stmt in body
                    )
                    lines[start - 1:end] = (
                        [f'{" " * block.col_offset}pass\n'] if emptied else []
                    )
                return ''.join(lines)

            @classmethod
            def reordered(cls, source, order):
                """``source`` with the steps' blocks rearranged, so the
                nth step's place holds step ``order[n]``."""
                lines = source.splitlines(keepends=True)
                if not lines[-1].endswith('\n'):
                    lines[-1] += '\n'
                steps = cls.find_calls(source)
                for step, index in zip(steps, order, strict=True):
                    moved = steps[index].block
                    if moved.col_offset != step.block.col_offset:
                        raise ValueError(
                            f"the test on line {moved.lineno} can't move to "
                            'a block indented differently, like an if'
                        )
                result, position = [], 0
                for step, index in zip(steps, order):
                    result += lines[position:step.start - 1]
                    result += lines[steps[index].start - 1:steps[index].end]
                    position = step.end
                return ''.join(result + lines[position:])

            def read_source(self):
                """The test file's source, if its steps still match the
                loaded ones, as step indexes are only valid until then."""
                source = self.mirror.read_text(encoding='utf-8')
                names = [
                    self.string_value(source, found.call.args[0])
                    for found in self.find_calls(source)
                ]
                if names != [step.name for step in self.steps]:
                    raise ValueError('it changed since the tests were loaded')
                return source

            def warn(self, error):
                display_message(
                    f"Can't change {self.mirror.name}: {error}",
                    'Tests',
                    QMessageBox.Warning,
                )

            @property
            def features(self):
                return self.parent.parent.pages['Features']

            def save(self, make_source, select=None):
                """Write the source ``make_source()`` returns to the test
                file, if it's valid Python, then reload the tree."""
                try:
                    source = make_source()
                    ast.parse(source)
                except (SyntaxError, ValueError) as e:
                    self.warn(e)
                else:
                    self.mirror.parent.mkdir(parents=True, exist_ok=True)
                    self.mirror.write_text(source, encoding='utf-8')
                self.load(select=select)

            def load(self, select=None):
                self.config_widget.hide()
                self.steps = []
                items = {}
                with block_signals(self.tree):
                    self.tree.clear()
                    if not self.mirror.is_file():
                        return
                    try:
                        self.steps = self.read_steps(self.mirror)
                    except SyntaxError as e:
                        display_message(
                            f"Can't read {self.mirror.name}: {e}",
                            'Tests',
                            QMessageBox.Warning,
                        )
                        return
                    folder_icon = QIcon(colorize_pixmap(
                        QPixmap(':/resources/icon-folder.png')
                    ))
                    folders = {}
                    features = self.features.descriptions()
                    for step in self.steps:
                        *path, name = self.PATH_SEPARATOR.split(step.name)
                        parent_item = self.tree.invisibleRootItem()
                        for depth, folder_name in enumerate(path, 1):
                            key = tuple(path[:depth])
                            if key not in folders:
                                folder = QTreeWidgetItem(
                                    parent_item, [folder_name]
                                )
                                folder.setData(0, Qt.UserRole, 'folder')
                                folder.setIcon(0, folder_icon)
                                folders[key] = folder
                            parent_item = folders[key]
                        item = QTreeWidgetItem(parent_item, [name])
                        item.setFlags(item.flags() & ~Qt.ItemIsDropEnabled)
                        if step.name not in features:
                            item.setForeground(0, QColor('red'))
                            item.setToolTip(0, 'Not a feature')
                        item.setData(0, self.STEP_ROLE, step.index)
                        items[step.index] = item
                self.tree.expandAll()
                if select in items:
                    self.tree.setCurrentItem(items[select])

            @staticmethod
            def item_path(item):
                names = []
                while item is not None:
                    names.append(item.text(0))
                    item = item.parent()
                return '/'.join(reversed(names))

            def tree_steps(self, parent_item=None):
                """``(index, path)`` of each step under ``parent_item``,
                in tree order."""
                if parent_item is None:
                    parent_item = self.tree.invisibleRootItem()
                steps = []
                for i in range(parent_item.childCount()):
                    child = parent_item.child(i)
                    index = child.data(0, self.STEP_ROLE)
                    if index is None:
                        steps += self.tree_steps(child)
                    else:
                        steps.append((index, self.item_path(child)))
                return steps

            def selected_step(self):
                item = self.tree.currentItem()
                index = item.data(0, self.STEP_ROLE) if item else None
                return None if index is None else self.steps[index]

            def add_item(self):
                item = self.tree.currentItem()
                if item is None:
                    after = None
                elif item.data(0, Qt.UserRole) == 'folder':
                    after = max(index for index, _ in self.tree_steps(item))
                else:
                    after = item.data(0, self.STEP_ROLE)

                tested = self.features.steps()
                dialog = QInputDialog(self)
                dialog.setWindowTitle('Add Test')
                dialog.setLabelText('Feature to test:')
                dialog.setComboBoxItems([
                    path for path in self.features.descriptions()
                    if path not in tested
                ])
                if exec_non_modal(dialog) != QDialog.Accepted:
                    return
                name = dialog.textValue()

                def added():
                    source = (
                        self.read_source() if self.mirror.is_file() else ''
                    )
                    if self.find_hooks(source):
                        return self.inserted(source, after, name)
                    if self.module_path is None:
                        signature = 'test_main(main, ui)'
                    else:
                        signature = 'Scaffolded_Test(self, main, ui)'
                    hook = (
                        f'def {signature}:\n'
                        f'    with ui.feature({name!r}):\n'
                        '        pass\n'
                    )
                    if source.strip():
                        return f'{source.rstrip()}\n\n\n{hook}'
                    return hook

                self.save(
                    added,
                    select=len(self.steps) if after is None else after + 1,
                )

            def delete_item(self):
                item = self.tree.currentItem()
                if item is None:
                    return
                if item.data(0, Qt.UserRole) == 'folder':
                    indexes = [index for index, _ in self.tree_steps(item)]
                    text = (
                        f"Delete the folder '{item.text(0)}' and its "
                        f'{len(indexes)} tests? This deletes their code '
                        f'from {self.mirror.name}.'
                    )
                else:
                    indexes = [item.data(0, self.STEP_ROLE)]
                    text = (
                        f"Delete the test '{item.text(0)}'? This deletes "
                        f'its code from {self.mirror.name}.'
                    )
                answer = display_message_box(
                    icon=QMessageBox.Warning,
                    title='Delete test',
                    text=text,
                    buttons=QMessageBox.Yes | QMessageBox.No,
                )
                if answer == QMessageBox.Yes:
                    self.save(
                        lambda: self.removed(self.read_source(), indexes)
                    )

            def on_dropped(self):
                order = [index for index, _ in self.tree_steps()]
                self.save(
                    lambda: self.reordered(self.read_source(), order)
                )

            def on_item_selected(self):
                step = self.selected_step()
                self.config_widget.setVisible(step is not None)
                if step is not None:
                    self.config_widget.load_config({
                        'description': self.features.descriptions().get(
                            step.name, ''
                        ),
                        'code': step.code,
                    })
                    self.config_widget.load()

            class Test_Step_Widget(ConfigJoined):
                def __init__(self, parent):
                    super().__init__(
                        parent=parent,
                        layout_type='horizontal',
                        resizable=True,
                    )
                    self.widgets = [
                        self.Description_Field(parent=self),
                        self.Code_Field(parent=self),
                    ]

                def build_schema(self):
                    super().build_schema()
                    self.splitter.setStretchFactor(0, 1)
                    self.splitter.setStretchFactor(1, 3)

                class Edge_Fields(ConfigFields):
                    """Fields that fill the widget, without margins."""

                    def __init__(self, parent, **kwargs):
                        super().__init__(parent=parent, **kwargs)
                        self.user_editable = False

                    def after_init(self):
                        self.layout.setContentsMargins(0, 0, 0, 0)
                        for i in range(self.layout.count()):
                            field_layout = self.layout.itemAt(i).layout()
                            if field_layout is not None:
                                field_layout.setContentsMargins(0, 0, 0, 0)
                        for editor in self.findChildren(QPlainTextEdit):
                            set_style_property(editor, 'edge', True)

                class Description_Field(Edge_Fields):
                    def __init__(self, parent):
                        super().__init__(
                            parent=parent,
                            schema=[{
                                'text': 'Description',
                                'type': str,
                                'default': '',
                                'stretch_x': True,
                                'stretch_y': True,
                                'readonly': True,
                                'label_position': None,
                            }],
                        )

                class Code_Field(Edge_Fields):
                    def __init__(self, parent):
                        super().__init__(
                            parent=parent,
                            schema=[{
                                'text': 'Code',
                                'type': str,
                                'default': '',
                                'num_lines': 2,
                                'stretch_x': True,
                                'stretch_y': True,
                                'highlighter': 'python',
                                'fold_mode': 'python',
                                'monospaced': True,
                                'readonly': True,
                                'label_position': None,
                            }],
                        )
