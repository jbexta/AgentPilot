"""Add source locations to AgentPilot context menus."""
import inspect
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Qt
from PySide6.QtGui import QContextMenuEvent, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QHeaderView, QLineEdit, QListView, QMenu, QPlainTextEdit,
    QTabBar, QTabWidget, QTextEdit, QTreeView, QWidget,
)
from shiboken6 import isValid

_ROOT = Path(__file__).resolve().parents[2]


@lru_cache
def _location(cls):
    source = cls.__module__
    try:
        path = Path(inspect.getfile(cls))
        source = str(path.relative_to(_ROOT) if path.is_relative_to(_ROOT) else path)
        line = getattr(cls, '__firstlineno__', None) or inspect.findsource(cls)[1] + 1
        source += f':{line}'
    except (OSError, TypeError, ValueError):
        # Database modules may have no source file on disk.
        pass
    return source


def _plugin(widget):
    module = type(widget).__module__
    return module.split('.')[1] if module.startswith('plugins.') else ''


def _label(value, index):
    raw = '' if value is None else str(value)
    text = ' '.join(raw[:80].split())
    return f"{text}{'…' if len(raw) > 80 else ''} [{index}]".strip()


def _view_item(view, pos):
    viewport = view.viewport()
    point = viewport.mapFromGlobal(pos)
    if not viewport.rect().contains(point):
        return
    if isinstance(view, QHeaderView):
        section = view.logicalIndexAt(point)
        if section >= 0:
            label = view.model().headerData(section, view.orientation())
            return f'Header  {_label(label, section)}'
        return

    index = view.indexAt(point)
    if not index.isValid():
        return
    if isinstance(view, QListView):
        return f'Item    {_label(index.data(), index.row())}'
    column = index.column()
    header = _label(index.model().headerData(column, Qt.Horizontal), column)
    if isinstance(view, QTreeView):
        path = []
        root = view.rootIndex()
        label_column = 0
        while label_column < column and view.isColumnHidden(label_column):
            label_column += 1
        while index.isValid() and index != root:
            name = index.siblingAtColumn(label_column).data()
            path.append(_label(name, index.row()))
            index = index.parent()
        return f'Item    {" / ".join(reversed(path))}\nColumn  {header}'
    return f'Row     {_label(index.data(), index.row())}\nColumn  {header}'


def _collection_items(chain, pos):
    # Snapshot the hit before a menu handler can change the selection or layout.
    members = set(map(id, chain))
    pages = []
    tab_page = linked = detail = child_index = None
    for owner in chain:
        if isinstance(owner, QTabBar):
            index = owner.tabAt(owner.mapFromGlobal(pos))
            if index >= 0:
                title = owner.tabText(index)
                detail = f'Tab     {_label(title, index)}'
                tabs = owner.parentWidget()
                if isinstance(tabs, QTabWidget):
                    tab_page = linked = tabs.widget(index)
                    members.add(id(tab_page))
        elif isinstance(owner, QAbstractItemView) and not detail:
            detail = _view_item(owner, pos)

        attrs = vars(owner)
        widgets = attrs.get('widgets')
        if not detail and child_index is None and isinstance(widgets, list):
            child_index = next((i for i, w in enumerate(widgets) if id(w) in members), None)

        mapping = attrs.get('pages')
        if not isinstance(mapping, dict):
            continue
        sidebar = attrs.get('settings_sidebar')
        buttons = getattr(sidebar, 'page_buttons', None) if id(sidebar) in members else None
        for group in (buttons or mapping, attrs.get('sections')):
            if not isinstance(group, dict):
                continue
            key = next((k for k, w in group.items() if id(w) in members), None)
            page = mapping.get(key) if key is not None else None
            if not isinstance(page, QWidget):
                continue
            if page is tab_page:
                if key != title:
                    detail += f' ({key})'
            else:
                pages.append((key, page))
                if linked is None and id(page) not in members:
                    linked = page
            break
    return pages, linked, detail, child_index


def describe_click(chain, items):
    pages, linked, detail, child_index = items
    target = chain[0]
    parent = chain[1] if len(chain) > 1 else None
    if isinstance(parent, QAbstractItemView) and isValid(parent) and parent.viewport() is target:
        target = parent
    owner = linked
    if owner is None or type(owner).__module__.startswith('PySide6.'):
        owner = None
        for widget in chain:
            module = type(widget).__module__
            if module.startswith(('plugins.', 'gui.pages.')):
                owner = widget
                break
            if owner is None and not module.startswith('PySide6.'):
                owner = widget
        if owner is None:
            owner = target

    lines = ['=== Edit ===']
    path = []
    last_plugin = ''
    for key, page in reversed(pages):
        plugin = _plugin(page)
        path.append(f'{key} ({plugin})' if plugin and plugin != last_plugin else str(key))
        last_plugin = plugin
    if path:
        lines.append('Page    ' + ' / '.join(path))

    name = type(owner).__name__
    plugin = _plugin(owner)
    if plugin and plugin != last_plugin:
        name += f' ({plugin})'
    if linked is None and owner is not target:
        parents = (owner,) if detail else chain[1:]
        ref = next((k for w in parents for k, v in vars(w).items() if v is target), None)
        if ref or not detail:
            name += f' · {ref or target.objectName() or type(target).__name__}'
    lines.append(f'Widget  {name}')
    if detail:
        lines.append(detail)
    elif child_index is not None:
        lines.append(f'Child   widgets[{child_index}]')
    if not type(owner).__module__.startswith('PySide6.'):
        lines.append(f'Source  {_location(type(owner))}')
    return '\n'.join(lines)


class EditContextFilter(QObject):
    pending = None

    def eventFilter(self, obj, event):
        if self.pending is None:
            if not isinstance(event, QContextMenuEvent) or not isinstance(obj, QWidget):
                return False
            pos = event.globalPos()
            target = (QApplication.widgetAt(pos) or obj) if event.reason() == QContextMenuEvent.Mouse else obj
            chain = []
            while target is not None:
                if isinstance(target, (QLineEdit, QPlainTextEdit, QTextEdit, QMenu)):
                    return False
                chain.append(target)
                target = target.parentWidget()
            # Let the widget open its own menu before providing a fallback.
            self.pending = (chain, pos, _collection_items(chain, pos))
            QTimer.singleShot(0, self._populate)
        elif isinstance(event, QShowEvent) and isinstance(obj, QMenu):
            self._populate(obj)
        return False

    def _populate(self, menu=None):
        if self.pending is None:
            return
        chain, pos, items = self.pending
        target = chain[0]
        self.pending = None
        if not isValid(target):
            return

        def edit():
            if isValid(target):
                main = self.parent()
                message = describe_click(chain, items)
                QTimer.singleShot(0, main, lambda: main.paste_edit_context(message))

        if menu is None:
            menu = QMenu(target)
            menu.addAction('Edit', edit)
            menu.aboutToHide.connect(menu.deleteLater)
            menu.popup(pos)
            return

        separator = menu.addSeparator() if menu.actions() else None
        action = menu.addAction('Edit', edit)

        def cleanup():
            for item in (action, separator):
                if item is not None and isValid(item):
                    menu.removeAction(item)
                    item.deleteLater()

        menu.aboutToHide.connect(cleanup, Qt.SingleShotConnection)
        # Qt placed this menu before Edit was added. Keep the new row on screen.
        bounds = menu.screen().availableGeometry()
        rect = menu.geometry()
        rect.setSize(menu.sizeHint().boundedTo(bounds.size()))
        if rect.bottom() > bounds.bottom():
            rect.moveBottom(bounds.bottom())
        if rect.right() > bounds.right():
            rect.moveRight(bounds.right())
        menu.setGeometry(rect)
