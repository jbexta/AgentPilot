from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, Qt
from PySide6.QtWidgets import QLabel, QTreeWidgetItem

from gui.widgets.config_fields import ConfigFields
from gui.widgets.config_tree import ConfigTree
from utils.helpers import block_signals, set_module_type

PATH_ROLE = Qt.UserRole + 2

BODY_FIELD = {
    'text': '', 'key': 'body', 'type': str, 'num_lines': 20,
    'stretch_x': True, 'stretch_y': True, 'label_position': None,
    'wrap_text': True, 'default': '',
}


@set_module_type(module_type='Widgets')
class MemoryFiles(ConfigTree):
    """Lists the markdown files of a coding agent's memory folder and edits
    the selected one, following changes the agent makes to them.

    Subclasses return the folder, or None, from ``directory``, and map a
    file to the fields of ``fields_schema`` with ``read`` and ``write``.
    """
    fields_schema = [BODY_FIELD]

    def __init__(self, parent, columns=None, **kwargs):
        self.propagate_config = True
        super().__init__(
            parent=parent,
            schema=columns or [
                {'text': 'Name', 'key': 'name', 'type': str, 'stretch': True},
            ],
            layout_type='horizontal',
            tree_header_hidden=columns is None,
            config_widget=ConfigFields(parent=self, schema=self.fields_schema),
            **kwargs,
        )
        self.propagate_config = False
        self.memory_dir = self._shown = self._written = None

        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.layout.insertWidget(0, self.notice)
        self.splitter.setSizes([300, 1000])

        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(lambda _: self.load())
        self.watcher.fileChanged.connect(lambda _: self.load())

    def notice_text(self):
        return ''

    def load(self, select=None):
        self.memory_dir = self.directory()
        self.splitter.setVisible(self.memory_dir is not None)
        self.notice.setText(self.notice_text())
        self.notice.setVisible(bool(self.notice.text()))

        select = select or self.selected_path()
        with block_signals(self.tree):
            self.tree.clear()
            for path in self.list_files():
                item = QTreeWidgetItem(self.tree, self.row_texts(path))
                item.setData(0, PATH_ROLE, str(path))
                if path == select:
                    self.tree.setCurrentItem(item)
        self.watch()

        path = self.selected_path()
        if path != self._shown or (path and path.read_text() != self._written):
            self.on_item_selected()

    def list_files(self):
        if not (self.memory_dir and self.memory_dir.is_dir()):
            return []
        return sorted(self.memory_dir.rglob('*.md'))

    def row_texts(self, path):
        return [str(path.relative_to(self.memory_dir))]

    def read(self, path):
        return {'body': path.read_text()}

    def write(self, path, config):
        path.write_text(config['body'])
        self._written = config['body']

    def selected_path(self):
        item = self.tree.currentItem()
        return Path(item.data(0, PATH_ROLE)) if item else None

    def on_item_selected(self):
        path = self.selected_path()
        self._shown = path
        self.toggle_config_widget('item' if path else None)
        if path is None:
            return
        self._written = path.read_text()
        self.config_widget.load_config(self.read(path))
        self.config_widget.load()

    def update_config(self):
        path = self.selected_path()
        if path is None:
            return
        self.write(path, self.config_widget.get_config())
        with block_signals(self.tree):
            for col, text in enumerate(self.row_texts(path)):
                self.tree.currentItem().setText(col, text)

    def watch(self):
        watched = self.watcher.files() + self.watcher.directories()
        if watched:
            self.watcher.removePaths(watched)
        if self.memory_dir and self.memory_dir.is_dir():
            self.watcher.addPaths([
                str(p) for p in [self.memory_dir, *self.memory_dir.rglob('*')]
            ])
        elif self.memory_dir:
            # Reloads when the folder is made
            self.watcher.addPath(str(next(
                p for p in self.memory_dir.parents if p.is_dir())))
