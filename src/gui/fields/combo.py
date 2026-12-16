from PySide6.QtCore import QEvent, QPersistentModelIndex, QSize, QSortFilterProxyModel
from PySide6.QtGui import QIcon, QStandardItem, QStandardItemModel, QColor, QPalette, Qt
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFrame,
    QLineEdit, QListView, QStyle, QStyleOptionComboBox, QStylePainter, QVBoxLayout,
)
from utils import sql

from utils.helpers import block_signals, get_text, set_module_type


class _HeaderAwareFilterProxy(QSortFilterProxyModel):
    """Keeps disabled (header) items visible regardless of filter text."""

    def filterAcceptsRow(self, source_row, source_parent):
        model = self.sourceModel()
        item = model.item(source_row)
        if item and not item.isEnabled():
            return True
        return super().filterAcceptsRow(source_row, source_parent)


class _FilterPopup(QFrame):
    """Popup with a filter text box and list view for BaseCombo."""

    def __init__(self, combo):
        super().__init__(combo, Qt.Popup | Qt.FramelessWindowHint)
        self.combo = combo
        self.setFrameShape(QFrame.NoFrame)

        self.setObjectName('comboFilterPopup')

        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(2)

        self.pinned_index = getattr(combo, 'pinned_index', None)

        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText('Filter...')
        if combo.count() > 20:
            layout.addWidget(self.filter_edit)
        else:
            self.filter_edit.hide()

        # Pinned item shown as a normal-looking single-row list
        if self.pinned_index is not None:
            self.pinned_view = QListView(self)
            self.pinned_view.setModel(combo.model())
            self.pinned_view.setRootIndex(combo.model().index(
                self.pinned_index, 0).parent())
            # Hide all rows except the pinned one
            for i in range(combo.model().rowCount()):
                if i != self.pinned_index:
                    self.pinned_view.setRowHidden(i, True)
            self.pinned_view.setFixedHeight(
                self.pinned_view.sizeHintForRow(0) + 2)
            self.pinned_view.setVerticalScrollBarPolicy(
                Qt.ScrollBarAlwaysOff)
            self.pinned_view.setHorizontalScrollBarPolicy(
                Qt.ScrollBarAlwaysOff)
            self.pinned_view.clicked.connect(
                lambda idx: self._select(idx.row()))
            layout.addWidget(self.pinned_view)

        self.proxy = _HeaderAwareFilterProxy(self)
        self.proxy.setSourceModel(combo.model())
        self.proxy.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.proxy.setFilterRole(Qt.DisplayRole)

        self.list_view = QListView(self)
        self.list_view.setModel(self.proxy)
        # Hide pinned row from the filtered list
        if self.pinned_index is not None:
            proxy_idx = self.proxy.mapFromSource(
                combo.model().index(self.pinned_index, 0))
            if proxy_idx.isValid():
                self.list_view.setRowHidden(proxy_idx.row(), True)
        layout.addWidget(self.list_view)

        self.filter_edit.textChanged.connect(self._on_filter_changed)
        self.list_view.clicked.connect(self._on_item_clicked)
        self.filter_edit.installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj is self.filter_edit and event.type() == QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown):
                self.list_view.keyPressEvent(event)
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                idx = self.list_view.currentIndex()
                if idx.isValid():
                    self._on_item_clicked(idx)
                return True
        return super().eventFilter(obj, event)

    def _on_filter_changed(self, text):
        self.proxy.setFilterFixedString(text)
        # Re-hide the pinned row after filter changes
        if self.pinned_index is not None:
            proxy_idx = self.proxy.mapFromSource(
                self.combo.model().index(self.pinned_index, 0))
            if proxy_idx.isValid():
                self.list_view.setRowHidden(proxy_idx.row(), True)

    def _select(self, source_row):
        self.combo.setCurrentIndex(source_row)
        self.close()

    def _on_item_clicked(self, proxy_index):
        source_index = self.proxy.mapToSource(proxy_index)
        item = self.combo.model().itemFromIndex(source_index)
        if item and not item.isEnabled():
            return
        self._select(source_index.row())

    def show_below(self, widget):
        """Position and show the popup below (or above) the widget."""
        screen = QApplication.screenAt(widget.mapToGlobal(
            widget.rect().center()))
        if screen is None:
            screen = QApplication.primaryScreen()
        screen_rect = screen.availableGeometry()
        max_h = int(screen_rect.height() * 0.8)

        pos = widget.mapToGlobal(widget.rect().bottomLeft())
        available_h = screen_rect.bottom() - pos.y()
        content_w = self.list_view.sizeHintForColumn(0) + 24
        self.resize(max(widget.width(), 200, content_w), min(max_h, available_h))
        self.move(pos)
        self.show()
        self.filter_edit.setFocus()
        self.filter_edit.clear()

        # Highlight current combo selection in the list
        current = self.combo.currentIndex()
        proxy_idx = self.proxy.mapFromSource(
            self.combo.model().index(current, 0))
        if proxy_idx.isValid():
            self.list_view.setCurrentIndex(proxy_idx)


@set_module_type('Fields')
class BaseCombo(QComboBox):
    """Keeps its items in its own model and leaves the QComboBox empty, as
    Qt builds ~10 hidden popup widgets for a combo with items, and the
    _FilterPopup replaces that popup."""
    option_schema = [
        {
            'text': 'Allow new',
            'key': 'f_allow_new',
            'type': bool,
            'default': False,
            'tooltip': 'Accept values that are not in the items',
        },
        {
            'text': 'Width',
            'key': 'f_width',
            'type': int,
            'minimum': 0,
            'maximum': 999,
            'step': 10,
            'default': 150,
        },
    ]

    def __init__(self, parent=None, **kwargs):
        super().__init__(parent)
        self.parent = parent
        self._filter_popup = None
        self._model = None
        self._current = QPersistentModelIndex()
        self._removing_current = False
        self._index_before_change = -1
        self._index_before_reset = -1
        self._shown_once = False
        self._size_hint = None
        self.setModel(QStandardItemModel(self))
        self.pinned_index = kwargs.pop('pinned_index', None)
        self.items = kwargs.pop('items', None)
        self.item_icons = kwargs.pop('item_icons', {})
        self.query = kwargs.pop('query', None)
        self.table_name = kwargs.get('table_name', None)
        self.fetch_keys = kwargs.get('fetch_keys', ('name',))
        self.allow_new = kwargs.get('allow_new', False)
        self.items_have_keys = kwargs.get('items_have_keys', True)
        self.value_type = kwargs.get('value_type', None)
        self._preferred_width = kwargs.get('width', 150)

        self.setMaximumWidth(self._preferred_width)

        if self.table_name and not self.query and self.fetch_keys:
            self.query = f"""
                SELECT {', '.join(self.fetch_keys)}
                FROM {self.table_name}
                -- ORDER BY pinned DESC, ordr, name
            """

        self.setFixedHeight(20)
        self.setMaximumWidth(200)
        self.load()
        self.currentIndexChanged.connect(self.on_index_changed)

    def showPopup(self):
        if self._filter_popup:
            self._filter_popup.deleteLater()
        self._filter_popup = _FilterPopup(self)
        self._filter_popup.show_below(self)

    def hidePopup(self):
        if self._filter_popup and self._filter_popup.isVisible():
            self._filter_popup.close()
        super().hidePopup()

    def wheelEvent(self, event):
        event.ignore()

    def _model_signals(self, model):
        return (
            (model.rowsAboutToBeInserted, self._on_rows_about_to_change),
            (model.rowsInserted, self._on_rows_inserted),
            (model.rowsAboutToBeRemoved, self._on_rows_about_to_be_removed),
            (model.rowsRemoved, self._on_rows_removed),
            (model.modelAboutToBeReset, self._on_model_about_to_be_reset),
            (model.modelReset, self._on_model_reset),
            (model.dataChanged, self._on_data_changed),
        )

    def model(self):
        return self._model

    def setModel(self, model):
        if self._model is not None:
            for signal, slot in self._model_signals(self._model):
                signal.disconnect(slot)
            if self._model.parent() is self:
                self._model.deleteLater()
        self._index_before_reset = self.currentIndex()
        self._model = model
        for signal, slot in self._model_signals(model):
            signal.connect(slot)
        self._on_model_reset()

    def _set_current(self, index, force=False):
        old_index = self.currentIndex()
        self._current = QPersistentModelIndex(self._model.index(index, 0))
        index = self.currentIndex()
        if force or index != old_index:
            self.update()
            self.currentIndexChanged.emit(index)
            self.currentTextChanged.emit(self.currentText())

    def _on_rows_about_to_change(self, parent, start, end):
        self._index_before_change = self.currentIndex()

    def _on_rows_inserted(self, parent, start, end):
        if not self._current.isValid() and start == 0 and end + 1 == self.count():
            self._set_current(0)
        else:
            self._emit_if_shifted()

    def _on_rows_about_to_be_removed(self, parent, start, end):
        self._on_rows_about_to_change(parent, start, end)
        self._removing_current = start <= self.currentIndex() <= end

    def _on_rows_removed(self, parent, start, end):
        if self._removing_current:
            self._set_current(min(start, self.count() - 1), force=True)
        else:
            self._emit_if_shifted()

    def _emit_if_shifted(self):
        self.update()
        if self.currentIndex() != self._index_before_change:
            self.currentIndexChanged.emit(self.currentIndex())

    def _on_data_changed(self, top_left, bottom_right, roles):
        self.update()

    def _on_model_about_to_be_reset(self):
        self._index_before_reset = self.currentIndex()

    def _on_model_reset(self):
        first_enabled = next(
            (row for row in range(self.count())
             if self._model.index(row, 0).flags() & Qt.ItemIsEnabled),
            -1,
        )
        self._current = QPersistentModelIndex()
        self._set_current(first_enabled, force=first_enabled != -1 or self._index_before_reset != -1)

    def count(self):
        return self._model.rowCount()

    def addItems(self, texts):
        for text in texts:
            self.addItem(text)

    def clear(self):
        self._model.removeRows(0, self.count())

    def itemData(self, index, role=Qt.UserRole):
        return self._model.index(index, 0).data(role)

    def itemText(self, index):
        return self.itemData(index, Qt.DisplayRole) or ''

    def findData(self, data, role=Qt.UserRole):
        return next((row for row in range(self.count()) if self.itemData(row, role) == data), -1)

    def findText(self, text):
        return self.findData(text, Qt.DisplayRole)

    def currentIndex(self):
        return self._current.row() if self._current.isValid() else -1

    def setCurrentIndex(self, index):
        self._set_current(index)

    def currentText(self):
        return self.itemText(self.currentIndex())

    def setCurrentText(self, text):
        index = self.findText(text)
        if index != -1:
            self.setCurrentIndex(index)

    def currentData(self, role=Qt.UserRole):
        return self.itemData(self.currentIndex(), role)

    def keyPressEvent(self, event):
        step = {Qt.Key_Up: -1, Qt.Key_Down: 1}.get(event.key())
        if step is None:
            super().keyPressEvent(event)
            return
        row = self.currentIndex() + step
        while 0 <= row < self.count() and not self._model.index(row, 0).flags() & Qt.ItemIsEnabled:
            row += step
        if 0 <= row < self.count():
            self.setCurrentIndex(row)

    def initStyleOption(self, option):
        super().initStyleOption(option)
        option.currentText = self.currentText()
        icon = self.itemData(self.currentIndex(), Qt.DecorationRole)
        if icon is not None:
            option.currentIcon = icon

    def paintEvent(self, event):
        painter = QStylePainter(self)
        painter.setPen(self.palette().color(QPalette.Text))
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        painter.drawComplexControl(QStyle.CC_ComboBox, option)
        painter.drawControl(QStyle.CE_ComboBoxLabel, option)

    def showEvent(self, event):
        if not self._shown_once:  # Qt's AdjustToContentsOnFirstShow
            self._shown_once = True
            self._size_hint = None
            self.updateGeometry()
        super().showEvent(event)

    def sizeHint(self):
        if not self.count():
            return super().sizeHint()
        if self._size_hint is None:
            metrics = self.fontMetrics()
            has_icons = [self.itemData(row, Qt.DecorationRole) is not None for row in range(self.count())]
            content_width = max(
                metrics.horizontalAdvance(self.itemText(row))
                + (self.iconSize().width() + 4 if has_icon else 0)
                for row, has_icon in enumerate(has_icons)
            )
            content_height = max(metrics.height(), 14) + 2
            if any(has_icons):
                content_height = max(content_height, self.iconSize().height() + 2)
            option = QStyleOptionComboBox()
            self.initStyleOption(option)
            content_size = QSize(content_width, content_height)
            self._size_hint = self.style().sizeFromContents(QStyle.CT_ComboBox, option, content_size, self)
        return self._size_hint

    def minimumSizeHint(self):
        return self.sizeHint() if self.count() else super().minimumSizeHint()

    def load(self):
        with block_signals(self):
            self.clear()
            if self.items:
                # If items are provided, use them directly
                try:
                    if isinstance(self.items, dict):
                        for key, value in self.items.items():
                            self.addItem(value, key)
                    else:
                        for item in self.items:
                            self.addItem(item, item)
                except Exception as e:
                    raise e
            elif self.query:
                # If a query is provided, fetch items from the database
                results = sql.get_results(self.query)
                for result in results:
                    if len(self.fetch_keys) == 1:
                        self.addItem(result[0], result[0])
                    elif len(self.fetch_keys) > 1:
                        self.addItem(result[0], result[1])

            if self.allow_new:
                self.addItem('< New >', '<NEW>')

            # roles = sql.get_results("SELECT name FROM roles", return_type='list')
            # for role in roles:
            #     self.addItem(role.title(), role)
            # # add a 'New Role' option
            # self.addItem('< New >', '<NEW>')

    def last_item(self):
        if self.model().rowCount() == 0:
            return None
        last_item = self.model().item(self.model().rowCount() - 1)
        return last_item

    def get_value(self):
        if self.currentIndex() == -1:
            return None
        value = self.itemData(self.currentIndex())
        if self.value_type and value is not None:
            try:
                value = self.value_type(value)
            except (ValueError, TypeError):
                pass
        return value

    def set_value(self, key):  # todo rename
        index = self.findData(key) if self.items_have_keys else self.findText(key)
        if index == -1:
            # Try the opposite search method as fallback
            index = self.findText(key) if self.items_have_keys else self.findData(key)
        if index == -1:
            last_item = self.last_item()
            if last_item:
                # Create a new item with the missing model key and set its color to red, and set the data to the model key
                item = QStandardItem(str(key))
                item.setForeground(QColor('red'))
                if self.items_have_keys:
                    item.setData(key, Qt.UserRole)
                self.model().appendRow(item)
                self.setCurrentIndex(self.model().rowCount() - 1)
                return
        self.setCurrentIndex(index)

    def addItem(self, text, data=None):
        item = QStandardItem(str(text))
        if data is not None:
            item.setData(data, Qt.UserRole)
        if self.item_icons and data in self.item_icons:
            item.setIcon(QIcon(self.item_icons[data]))
        self._model.appendRow(item)

    # def addItem(self, *args):
    #     with block_signals(self):
    #         super().addItem(*args)
    #
    # def addItems(self, texts):  # todo clean
    #     with block_signals(self):
    #         super().addItems(texts)

    def on_index_changed(self, index):
        if self.itemData(index) == '<NEW>':
            new_name, ok = get_text(self, "New Item", "Enter the name for the new item:")
            if ok and new_name:
                sql.execute(f"INSERT INTO `{self.table_name}` (name) VALUES (?)", (new_name,))  # .lower(),))

                self.load()

                new_index = self.findText(new_name)  # .title())
                if new_index != -1:
                    self.setCurrentIndex(new_index)
            else:
                # If dialog was cancelled or empty input, revert to previous selection
                self.setCurrentIndex(self.findData('<NEW>') - 1)
        if self.parent:
            self.parent.update_config()