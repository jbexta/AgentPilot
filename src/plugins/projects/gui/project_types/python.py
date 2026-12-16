import asyncio
import os
from pathlib import Path

import qasync
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QTextCursor
from PySide6.QtWidgets import (
    QHeaderView, QLabel, QTreeWidget, QTreeWidgetItem,
)

from gui.gui_utils.icon_button import IconButton
from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout
from gui.widgets.config_widget import ConfigWidget
from plugins.projects.gui.project_types.general import GeneralProject
from plugins.projects.utils.complexity import (
    CHURN_DAYS, git_churn, python_complexity,
)
from utils.helpers import set_module_type


@set_module_type(module_type='Project_types')
class PythonProject(GeneralProject):
    def __init__(self, parent):
        super().__init__(parent=parent)
        side_tabs = self.widgets[1]
        side_tabs.pages['Metrics'] = self.Project_Metrics(parent=side_tabs)

    class Project_Metrics(ConfigWidget):
        """The cyclomatic complexity, length and nesting depth of each
        function in the project's Python, under its folders, file and
        class, with each file's git churn. A function's hotspot is its file's
        churn times its complexity. Folders, files and classes show the
        highest of each beneath them, and the sum of their LOC."""
        COLUMNS = {
            'Complexity': 'Cyclomatic complexity',
            'LOC': 'Lines in the function, or the functions beneath',
            'Max depth': 'Deepest nesting of blocks in the function',
            'Churn': f'Commits to the file in the last {CHURN_DAYS} days',
            'Hotspot': 'Churn × complexity',
        }
        GRADE_COLORS = (
            (5, '#ff6aab73'),
            (10, '#ffa5c261'),
            (20, '#ffe5c07b'),
            (30, '#ffe09b5b'),
            (40, '#ffe06c5b'),
        )
        WORST_COLOR = '#ffd9534f'

        def __init__(self, parent):
            super().__init__(parent=parent)
            self.propagate_config = False
            self.working_dir = ''
            self.scored_dir = None

            self.status = QLabel(self)
            refresh_btn = IconButton(
                parent=self,
                icon_path=':/resources/icon-refresh.png',
                target=self.refresh,
                tooltip='Recalculate',
            )

            self.tree = QTreeWidget(self)
            self.tree.setHeaderLabels(['Name', *self.COLUMNS])
            for column, tooltip in enumerate(self.COLUMNS.values(), 1):
                self.tree.headerItem().setToolTip(column, tooltip)
            self.tree.setUniformRowHeights(True)
            header = self.tree.header()
            header.setStretchLastSection(False)
            header.setSectionResizeMode(QHeaderView.ResizeToContents)
            header.setSectionResizeMode(0, QHeaderView.Stretch)
            self.tree.itemDoubleClicked.connect(self.open_item)

            toolbar = CHBoxLayout()
            toolbar.addWidget(self.status, 1)
            toolbar.addWidget(refresh_btn)

            self.layout = CVBoxLayout(self)
            self.layout.addLayout(toolbar)
            self.layout.addWidget(self.tree, 1)

        def load(self):
            self.working_dir = self.parent.parent.get_config().get(
                'working_dir', ''
            )
            if self.isVisible() and self.scored_dir != self.working_dir:
                self.refresh()

        def showEvent(self, event):
            super().showEvent(event)
            if self.scored_dir != self.working_dir:
                self.refresh()

        @qasync.asyncSlot()
        async def refresh(self):
            working_dir = self.scored_dir = self.working_dir
            self.tree.clear()
            if not os.path.isdir(working_dir):
                self.status.setText('No project folder')
                return
            self.status.setText('Calculating...')
            rows, churn = await asyncio.gather(
                asyncio.to_thread(python_complexity, working_dir),
                asyncio.to_thread(git_churn, working_dir),
            )
            if (not shiboken6.isValid(self.tree)
                    or working_dir != self.working_dir):
                return
            self.populate(rows, churn)

        def populate(self, rows, churn):
            self.tree.clear()
            self.tree.setSortingEnabled(False)
            root = self.tree.invisibleRootItem()
            items = {}
            rel_path = None
            for row in rows:
                if row['path'] != rel_path:
                    rel_path = row['path']
                    path = Path(rel_path)
                    file_path = Path(self.working_dir, path)
                    file_churn = (None if churn is None
                                  else churn[path.as_posix()])
                parts = path.parts + tuple(row.get('qualname', '').split('.'))
                parent = root
                for depth, part in enumerate(filter(None, parts), 1):
                    key = parts[:depth]
                    if key not in items:
                        items[key] = QTreeWidgetItem(parent, [part])
                        if depth == len(path.parts):
                            items[key].setData(
                                0, Qt.UserRole, (file_path, None)
                            )
                            if file_churn is not None:
                                items[key].setData(
                                    4, Qt.DisplayRole, file_churn
                                )
                    parent = items[key]

                if 'error' in row:
                    parent.setToolTip(0, row['error'])
                    parent.setForeground(0, QColor(self.WORST_COLOR))
                    continue
                hotspot = (None if file_churn is None
                           else file_churn * row['complexity'])
                for column, value in (
                        (1, row['complexity']), (2, row['loc']),
                        (3, row['depth']), (5, hotspot)):
                    if value is not None:
                        parent.setData(column, Qt.DisplayRole, value)
                parent.setData(0, Qt.UserRole, (file_path, row['line']))
                parent.setToolTip(0, f'Line {row["line"]}')

            total_loc = sum(
                self.fill_highest(root.child(i))[1] or 0
                for i in range(root.childCount())
            )
            self.tree.setSortingEnabled(True)
            self.tree.sortByColumn(1, Qt.DescendingOrder)

            scores = [row for row in rows if 'error' not in row]
            files = {row['path'] for row in rows}
            errors = len(rows) - len(scores)
            self.status.setText(
                f'{len(scores)} functions in {len(files)} files, '
                f'{total_loc} LOC'
                + (f', {errors} not parsed' if errors else '')
                + ('' if churn is not None else ', no git history')
            )

        def fill_highest(self, item):
            """Fill each column *item* has no value for with the highest
            beneath it, or the sum for LOC, and colour its complexity by
            grade. Returns the filled value of each column, or its own."""
            own = [
                item.data(column, Qt.DisplayRole)
                for column in range(1, len(self.COLUMNS) + 1)
            ]
            highest = own.copy()
            child_loc = 0
            for i in range(item.childCount()):
                values = self.fill_highest(item.child(i))
                child_loc += values[1] or 0
                for j, value in enumerate(values):
                    if value is not None and (highest[j] is None
                                              or value > highest[j]):
                        highest[j] = value
            if own[1] is None:
                highest[1] = child_loc or None
            for column, (value, top) in enumerate(zip(own, highest), 1):
                if value is None and top is not None:
                    item.setData(column, Qt.DisplayRole, top)
            score = item.data(1, Qt.DisplayRole)
            if score is not None:
                item.setForeground(1, QColor(next(
                    (c for limit, c in self.GRADE_COLORS if score <= limit),
                    self.WORST_COLOR,
                )))
            return highest

        def open_item(self, item):
            location = item.data(0, Qt.UserRole)
            if not location:
                return
            path, line = location
            files = self.parent.pages['Files']
            files.set_current_file(path)
            self.parent.goto_page('Files')
            studio = files.file_preview.open_files.get(str(path))
            editor = getattr(studio, 'editor', None)
            if editor and line:
                block = editor.document().findBlockByNumber(line - 1)
                editor.setTextCursor(QTextCursor(block))
                editor.centerCursor()
